"""
source_guard.py — what a caller may name as ``dataset_uri``
============================================================
``POST /inference`` takes the dataset location from the request body and the
service then fetches it: ``requests.head`` for the size, pandas / fsspec for the
rows. CodeQL (1.0.0 release scan) traced the body straight into both, so a
caller could point this service — which runs inside the cluster, behind a public
gateway, with a GCP service account mounted — at ``http://169.254.169.254/...``,
at a Ray dashboard, or at ``/tmp/gcp_sa.json``.

``resolve_dataset_source`` is the gate every ``dataset_uri`` passes before
anything is fetched:

* ``gs:// s3:// az:// abfs://`` pass through — the object store authenticates.
* ``http(s)://`` must resolve to public addresses only. Redirects are walked by
  hand (``HEAD``, never auto-followed) and every hop is checked the same way;
  the loader is handed the URL of the final hop.
* SQL URIs (``postgresql mysql mssql``) may name private networks — that is
  where databases live — but never loopback, link-local or the metadata range.
* A filesystem path (bare or ``file://``) is served only from under
  ``INFERENCE_LOCAL_DATA_ROOT``; with it unset, none is. ``..`` anywhere, a NUL
  byte and a symlink that leaves the root are refused. ``sqlite://`` names a
  file on this service's filesystem and is refused.
* Anything else (``ftp://``, ``gopher://``, ``dict://`` …) is refused.

A refusal is a ``DatasetSourceError`` (a ``ValueError``); the server turns it
into a 400 that names the reason and never the path it would have touched.
"""
from __future__ import annotations

import ipaddress
import os
import socket
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Tuple
from urllib.parse import unquote, urljoin, urlparse

import requests


class DatasetSourceError(ValueError):
    """The request names a source this service refuses to read (a 400, not a 500)."""


LOCAL_DATA_ROOT_ENV = "INFERENCE_LOCAL_DATA_ROOT"
MAX_REDIRECTS = 5

_OBJECT_STORE_SCHEMES = ("gs", "s3", "az", "abfs", "abfss")
_HTTP_SCHEMES = ("http", "https")
_SQL_SCHEMES = ("postgresql", "postgres", "mysql", "mssql")
_NAT64 = ipaddress.ip_network("64:ff9b::/96")


# --------------------------------------------------------------------------- #
# Addresses
# --------------------------------------------------------------------------- #

def _embedded_ipv4(ip: ipaddress._BaseAddress) -> ipaddress._BaseAddress:
    """An IPv6 address that only wraps an IPv4 one is judged as that IPv4 address."""
    if ip.version != 6:
        return ip
    if ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    if ip in _NAT64:
        return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    if ip.sixtofour is not None:
        return ip.sixtofour
    if ip.teredo is not None:
        return ip.teredo[1]
    return ip


def address_is_refused(ip: ipaddress._BaseAddress, *, allow_private: bool = False) -> bool:
    """Loopback, link-local (incl. 169.254.169.254), unspecified, multicast and
    reserved addresses are always refused. With ``allow_private`` false, so is
    everything else that is not globally routable (RFC 1918, 100.64/10, ULA …)."""
    ip = _embedded_ipv4(ip)
    if ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast or ip.is_reserved:
        return True
    if allow_private:
        return False
    return not ip.is_global


def check_host(host: Optional[str], port: Optional[int], *, allow_private: bool = False) -> None:
    """Resolve ``host`` and refuse it when any address it resolves to is refused
    (all-or-nothing, so a round-robin name cannot smuggle one internal address in)."""
    if not host:
        raise DatasetSourceError("URL has no host")
    try:
        infos = socket.getaddrinfo(host, port or 0, proto=socket.IPPROTO_TCP)
    except (socket.gaierror, UnicodeError, OSError) as exc:
        raise DatasetSourceError(f"host {host!r} does not resolve") from exc
    addresses = set()
    for info in infos:
        try:
            addresses.add(ipaddress.ip_address(str(info[4][0]).split("%", 1)[0]))
        except ValueError:
            continue
    if not addresses:
        raise DatasetSourceError(f"host {host!r} does not resolve")
    for ip in addresses:
        if address_is_refused(ip, allow_private=allow_private):
            raise DatasetSourceError(f"host {host!r} resolves to a non-public address")


# --------------------------------------------------------------------------- #
# Local paths
# --------------------------------------------------------------------------- #

def local_data_root() -> Optional[Path]:
    root = os.getenv(LOCAL_DATA_ROOT_ENV, "").strip()
    return Path(root).resolve() if root else None


def local_source(uri: str, root: Optional[Path] = None) -> str:
    """The resolved path under the local data root for a bare path or ``file://``
    URI. Refuses (``DatasetSourceError``) a ``..`` segment anywhere, a NUL byte,
    any local source when no root is configured, and any path — absolute,
    relative or via a symlink — that resolves outside the root."""
    if not isinstance(uri, str) or not uri or "\x00" in uri:
        raise DatasetSourceError("dataset_uri must be a non-empty string")
    raw = unquote(urlparse(uri).path) if uri.startswith("file://") else uri
    if ".." in raw.replace("\\", "/").split("/"):
        raise DatasetSourceError("dataset_uri must not contain a '..' segment")
    root = root if root is not None else local_data_root()
    if root is None:
        raise DatasetSourceError(f"local paths are not served ({LOCAL_DATA_ROOT_ENV} is unset)")
    candidate = Path(raw) if os.path.isabs(raw) else root / raw
    try:
        resolved = candidate.resolve()
    except (OSError, RuntimeError) as exc:  # unreadable or looping symlink chain
        raise DatasetSourceError(f"path cannot be resolved: {exc.__class__.__name__}") from exc
    if not resolved.is_relative_to(root):
        raise DatasetSourceError("path is outside the local data root")
    return str(resolved)


# --------------------------------------------------------------------------- #
# URIs
# --------------------------------------------------------------------------- #

def is_http_uri(uri: str) -> bool:
    return urlparse(uri).scheme.lower() in _HTTP_SCHEMES


def check_dataset_uri(uri: object) -> str:
    """Validate one URI without fetching it. Returns the URI to use downstream:
    a local source comes back as its resolved path, everything else unchanged."""
    if not isinstance(uri, str) or not uri.strip() or "\x00" in uri:
        raise DatasetSourceError("dataset_uri must be a non-empty string")
    uri = uri.strip()
    parsed = urlparse(uri)
    scheme = parsed.scheme.lower()
    if scheme in ("", "file"):
        return local_source(uri)
    if scheme in _OBJECT_STORE_SCHEMES:
        return uri
    try:
        port = parsed.port
    except ValueError as exc:
        raise DatasetSourceError("URL has an invalid port") from exc
    if scheme in _HTTP_SCHEMES:
        check_host(parsed.hostname, port)
        return uri
    base = scheme.split("+", 1)[0]
    if base in _SQL_SCHEMES:
        check_host(parsed.hostname, port, allow_private=True)
        return uri
    if base == "sqlite":
        raise DatasetSourceError("sqlite names a file on this service's filesystem; it is not served")
    raise DatasetSourceError(f"scheme {scheme!r} is not served")


def resolve_http_source(url: str, *, timeout: float = 10) -> Tuple[str, Optional[requests.Response]]:
    """``HEAD`` the URL, walking at most ``MAX_REDIRECTS`` redirects by hand and
    checking every hop with ``check_dataset_uri``. Returns the final URL and its
    response, or ``None`` for the response when the server could not be reached
    (the loader then decides). A hop that leaves http(s) or lands on a refused
    address raises ``DatasetSourceError``."""
    current = url
    for _ in range(MAX_REDIRECTS + 1):
        if not is_http_uri(current):
            raise DatasetSourceError("redirect leaves http(s)")
        check_dataset_uri(current)
        try:
            resp = requests.head(current, allow_redirects=False, timeout=timeout)
        except requests.RequestException:
            return current, None
        location = resp.headers.get("Location") if resp.status_code in (301, 302, 303, 307, 308) else None
        if not location:
            return current, resp
        current = urljoin(current, location)
    raise DatasetSourceError(f"more than {MAX_REDIRECTS} redirects")


@dataclass(frozen=True)
class DatasetSource:
    uri: str                    # what the loader may open
    size: Optional[int] = None  # Content-Length of an http(s) source, when the server said


def resolve_dataset_source(uri: object, *, timeout: float = 10) -> DatasetSource:
    """The gate: validate ``uri`` and, for http(s), settle its redirects."""
    checked = check_dataset_uri(uri)
    if not is_http_uri(checked):
        return DatasetSource(checked)
    final_url, resp = resolve_http_source(checked, timeout=timeout)
    size = resp.headers.get("Content-Length") if resp is not None else None
    try:
        return DatasetSource(final_url, int(size) if size else None)
    except ValueError:
        return DatasetSource(final_url)
