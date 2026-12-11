"""Cheap "does this image tag exist?" check, run before a cluster is created.

A RayCluster pinned to a tag that is not in the registry does not fail: its pods
sit in ImagePullBackOff and, on Autopilot, are billed for it. One such cluster ran
for 33 days. This asks the registry (one manifest HEAD, no layers pulled) and
fails the creation with a plain message when the answer is a definite "no".

The answer is three-valued on purpose. ``missing`` is the only one that blocks:
a private registry we cannot authenticate to, a network error or an unknown
registry are ``unknown`` and let the creation go on (the pod watcher in
``create_ray_cluster`` and the reaper catch a bad image later). A bare image name
(a kind cluster's side-loaded image) and localhost registries are ``skipped``.

``RAY_IMAGE_PREFLIGHT=0`` turns the check off (air-gapped installs).
"""
from __future__ import annotations

import base64
import json
import logging
import os
import re
import time
import urllib.error
import urllib.request
from typing import Callable, Dict, Optional, Tuple

logger = logging.getLogger(__name__)

EXISTS, MISSING, UNKNOWN, SKIPPED = "exists", "missing", "unknown", "skipped"
_ACCEPT = ", ".join([
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.docker.distribution.manifest.v2+json",
])
_CACHE_S = 600
_cache: Dict[str, Tuple[float, str]] = {}

# (method, url, headers) -> (status, response headers); swapped in tests.
Fetch = Callable[[str, str, Dict[str, str]], Tuple[int, Dict[str, str]]]


class ImageNotFound(RuntimeError):
    """The configured image is not in its registry."""


def enabled() -> bool:
    return os.getenv("RAY_IMAGE_PREFLIGHT", "1").strip().lower() not in {"0", "false", "no"}


def parse(image: str) -> Optional[Tuple[str, str, str]]:
    """(registry host, repository, tag or digest), or None for a bare/local name."""
    ref = image.strip()
    digest = ""
    if "@" in ref:
        ref, digest = ref.split("@", 1)
    tag = "latest"
    last = ref.rsplit("/", 1)[-1]
    if ":" in last:
        ref, tag = ref.rsplit(":", 1)
    parts = ref.split("/")
    first = parts[0]
    if len(parts) > 1 and ("." in first or ":" in first or first == "localhost"):
        host, repo = first, "/".join(parts[1:])
    elif len(parts) == 1 and "." not in first:
        # "name" or "name:tag": a side-loaded local image, not a registry address.
        return None
    else:
        host, repo = "registry-1.docker.io", ref if len(parts) > 1 else f"library/{ref}"
    return host, repo, digest or tag


def _http(method: str, url: str, headers: Dict[str, str]) -> Tuple[int, Dict[str, str]]:
    req = urllib.request.Request(url, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=float(os.getenv("RAY_IMAGE_PREFLIGHT_TIMEOUT_S", "5"))) as resp:
            return resp.status, dict(resp.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers or {})


def _google_basic(host: str) -> Optional[str]:
    if not (host.endswith("gcr.io") or host.endswith("pkg.dev")):
        return None
    try:
        import google.auth
        import google.auth.transport.requests

        creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
        creds.refresh(google.auth.transport.requests.Request())
        return "Basic " + base64.b64encode(f"oauth2accesstoken:{creds.token}".encode()).decode()
    except Exception:  # noqa: BLE001 - no credentials means "unknown", not an error
        return None


def _bearer_token(challenge: str, fetch_json: Callable[[str], dict]) -> Optional[str]:
    fields = dict(re.findall(r'(\w+)="([^"]*)"', challenge))
    realm = fields.get("realm")
    if not realm:
        return None
    query = "&".join(f"{k}={fields[k]}" for k in ("service", "scope") if k in fields)
    body = fetch_json(f"{realm}?{query}" if query else realm)
    return body.get("token") or body.get("access_token")


def _fetch_json(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=float(os.getenv("RAY_IMAGE_PREFLIGHT_TIMEOUT_S", "5"))) as resp:
        return json.loads(resp.read().decode() or "{}")


def check(image: str, *, fetch: Optional[Fetch] = None, fetch_json: Optional[Callable[[str], dict]] = None) -> str:
    """One of EXISTS, MISSING, UNKNOWN, SKIPPED. Never raises."""
    if not enabled() or not image:
        return SKIPPED
    parsed = parse(image)
    if parsed is None or parsed[0].startswith("localhost") or parsed[0].startswith("127."):
        return SKIPPED
    cached = _cache.get(image)
    if cached and time.time() - cached[0] < _CACHE_S:
        return cached[1]
    host, repo, ref = parsed
    do = fetch or _http
    url = f"https://{host}/v2/{repo}/manifests/{ref}"
    headers = {"Accept": _ACCEPT}
    result = UNKNOWN
    try:
        auth = _google_basic(host) if fetch is None else None
        if auth:
            headers["Authorization"] = auth
        status, resp = do("HEAD", url, headers)
        if status == 401 and "Authorization" not in headers:
            challenge = next((v for k, v in resp.items() if k.lower() == "www-authenticate"), "")
            token = _bearer_token(challenge, fetch_json or _fetch_json) if challenge.lower().startswith("bearer") else None
            if token:
                headers["Authorization"] = f"Bearer {token}"
                status, resp = do("HEAD", url, headers)
        if status == 200:
            result = EXISTS
        elif status == 404:
            result = MISSING
    except Exception as exc:  # noqa: BLE001
        logger.info("[image-check] could not check %s: %s", image, exc)
    if result != UNKNOWN:
        _cache[image] = (time.time(), result)
    return result


def require(image: str, *, setting: str = "the configured image", **kwargs) -> str:
    """Raise :class:`ImageNotFound` when the registry says the image is not there."""
    result = check(image, **kwargs)
    if result == MISSING:
        raise ImageNotFound(
            f"The image '{image}' does not exist in its registry, so a Ray cluster built from it would "
            f"never start (its pods would sit in ImagePullBackOff and still be billed). Fix {setting} "
            "to a tag that exists, or set RAY_IMAGE_PREFLIGHT=0 to skip this check."
        )
    if result == UNKNOWN:
        logger.warning("[image-check] could not confirm that %s exists; continuing", image)
    return result
