"""The inference service fetches only what a caller may name.

``POST /inference`` on ``app/agents/mta_v2/inference_service_image/server.py`` takes
``dataset_uri`` from the body and, before this fix, handed it straight to
``requests.head(..., allow_redirects=True)`` and ``os.path.isfile`` / ``getsize``
(CodeQL py/full-ssrf and py/path-injection, 1.0.0 release scan), then to the
loader. The service runs in the cluster behind a public gateway with a GCP
service account mounted, so ``http://169.254.169.254/...``, a Ray dashboard or
``/tmp/gcp_sa.json`` were all one request away. These tests pin the gate
(``source_guard.resolve_dataset_source``): public addresses only for http(s),
redirects walked by hand and checked per hop, local paths confined to
``INFERENCE_LOCAL_DATA_ROOT`` or refused, a 400 that names the reason — and the
legitimate object-store, public-http and in-root sources still reach the model.

The image is a flat module tree (``uvicorn server:app``), so its files are loaded
by path under private names; nothing here touches ``sys.path``.
"""
from __future__ import annotations

import importlib.util
import ipaddress
import socket
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("requests")

IMAGE_DIR = Path(__file__).resolve().parents[1] / "app" / "agents" / "mta_v2" / "inference_service_image"

PUBLIC = {"data.example.com": ["93.184.216.34"], "cdn.example.net": ["151.101.1.69", "2606:2800:220:1:248:1893:25c8:1946"]}
INTERNAL = {
    "metadata.google.internal": ["169.254.169.254"],
    "localhost": ["127.0.0.1"],
    "ray-head.ray.svc": ["10.42.0.9"],
    "round-robin.example.com": ["93.184.216.34", "10.0.0.5"],
}


def _fake_getaddrinfo(host, port, *args, **kwargs):
    try:
        addrs = [str(ipaddress.ip_address(host.strip("[]")))]
    except ValueError:
        addrs = {**PUBLIC, **INTERNAL}.get(host)
    if not addrs:
        raise socket.gaierror(8, "nodename nor servname provided")
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port or 0)) for a in addrs]


def _load(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def guard():
    saved = {k: sys.modules.get(k) for k in ("source_guard",)}
    mod = _load("source_guard", IMAGE_DIR / "source_guard.py")
    yield mod
    for k, v in saved.items():
        sys.modules.pop(k, None)
        if v is not None:
            sys.modules[k] = v


@pytest.fixture
def dns(guard, monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", _fake_getaddrinfo)


# address_is_refused -----------------------------------------------------------------------

@pytest.mark.parametrize("ip", [
    "169.254.169.254", "127.0.0.1", "127.8.8.8", "0.0.0.0", "10.0.0.1", "172.16.5.5", "192.168.1.1",
    "100.64.0.1", "192.0.0.1", "198.18.0.1", "240.0.0.1", "224.0.0.1",
    "::1", "::", "fe80::1", "fd00::1", "ff02::1",
    "::ffff:169.254.169.254", "::ffff:127.0.0.1", "::ffff:10.0.0.1",   # IPv4-mapped
    "64:ff9b::a9fe:a9fe", "64:ff9b::7f00:1",                          # NAT64
    "2002:a9fe:a9fe::1",                                              # 6to4
])
def test_non_public_addresses_are_refused(guard, ip):
    assert guard.address_is_refused(ipaddress.ip_address(ip)) is True


@pytest.mark.parametrize("ip", ["8.8.8.8", "93.184.216.34", "2001:4860:4860::8888", "::ffff:8.8.8.8"])
def test_public_addresses_pass(guard, ip):
    assert guard.address_is_refused(ipaddress.ip_address(ip)) is False


def test_allow_private_admits_rfc1918_but_never_loopback_or_metadata(guard):
    assert guard.address_is_refused(ipaddress.ip_address("10.0.0.5"), allow_private=True) is False
    for ip in ("127.0.0.1", "169.254.169.254", "0.0.0.0", "::1", "::ffff:169.254.169.254"):
        assert guard.address_is_refused(ipaddress.ip_address(ip), allow_private=True) is True, ip


# check_dataset_uri: network sources --------------------------------------------------------

@pytest.mark.parametrize("uri", [
    "http://169.254.169.254/computeMetadata/v1/instance/service-accounts/default/token",
    "http://metadata.google.internal/computeMetadata/v1/",
    "http://localhost:8265/api/jobs/",
    "http://127.0.0.1/", "http://0.0.0.0/", "http://[::1]/", "http://[::ffff:169.254.169.254]/",
    "http://10.0.0.5/data.csv", "https://ray-head.ray.svc:8265/",
    "http://round-robin.example.com/data.csv",   # one of its addresses is internal
    "https://nonexistent.invalid/data.csv",      # does not resolve
    "http:///data.csv",                          # no host
    "http://data.example.com:99999/x.csv",       # invalid port
])
def test_http_to_non_public_hosts_is_refused(guard, dns, uri):
    with pytest.raises(guard.DatasetSourceError):
        guard.check_dataset_uri(uri)


@pytest.mark.parametrize("uri", ["https://data.example.com/data.csv", "http://cdn.example.net:8443/d.parquet?format=parquet"])
def test_http_to_public_hosts_passes_unchanged(guard, dns, uri):
    assert guard.check_dataset_uri(uri) == uri


@pytest.mark.parametrize("uri", ["gs://bucket/path/data.csv", "s3://bucket/data.parquet", "az://acct/cont/data.csv",
                                 "abfs://cont@acct.dfs.core.windows.net/data.csv"])
def test_object_store_uris_pass_unchanged(guard, uri):
    assert guard.check_dataset_uri(uri) == uri


@pytest.mark.parametrize("uri", ["ftp://data.example.com/data.csv", "gopher://data.example.com/", "dict://data.example.com/",
                                 "javascript:alert(1)", "sqlite:////tmp/gcp_sa.json/t", "sqlite:///x.db/t"])
def test_other_schemes_are_refused(guard, dns, uri):
    with pytest.raises(guard.DatasetSourceError, match="not served"):
        guard.check_dataset_uri(uri)


def test_sql_may_name_private_networks_but_not_loopback_or_metadata(guard, dns):
    ok = "postgresql://u:p@ray-head.ray.svc:5432/db/table"
    assert guard.check_dataset_uri(ok) == ok
    assert guard.check_dataset_uri("mysql+pymysql://u:p@10.0.0.5/db/t") == "mysql+pymysql://u:p@10.0.0.5/db/t"
    for uri in ("postgresql://u:p@127.0.0.1:5432/db/t", "postgresql://u:p@169.254.169.254/db/t", "mssql://u:p@localhost/db/t"):
        with pytest.raises(guard.DatasetSourceError):
            guard.check_dataset_uri(uri)


@pytest.mark.parametrize("uri", [None, "", "   ", 42, "gs://bucket/a\x00b.csv"])
def test_garbage_is_refused(guard, uri):
    with pytest.raises(guard.DatasetSourceError):
        guard.check_dataset_uri(uri)


# check_dataset_uri / local_source: filesystem sources ---------------------------------------

@pytest.mark.parametrize("uri", ["/tmp/gcp_sa.json", "/etc/passwd", "file:///etc/passwd", "./data.csv", "data.csv", "~/data.csv"])
def test_without_a_root_no_filesystem_source_is_served(guard, monkeypatch, uri):
    monkeypatch.delenv(guard.LOCAL_DATA_ROOT_ENV, raising=False)
    with pytest.raises(guard.DatasetSourceError, match="not served"):
        guard.check_dataset_uri(uri)


@pytest.mark.parametrize("uri", ["../../etc/passwd", "a/../../etc/passwd", "file:///data/../etc/passwd", "/data/sub/../../etc/passwd"])
def test_a_dotdot_segment_is_refused(guard, tmp_path, monkeypatch, uri):
    monkeypatch.setenv(guard.LOCAL_DATA_ROOT_ENV, str(tmp_path))
    with pytest.raises(guard.DatasetSourceError, match="'..'"):
        guard.check_dataset_uri(uri)


def test_paths_outside_the_root_are_refused_even_via_symlink(guard, tmp_path, monkeypatch):
    root = tmp_path / "data"
    root.mkdir()
    outside = tmp_path / "gcp_sa.json"
    outside.write_text("{}")
    (root / "escape.csv").symlink_to(outside)
    monkeypatch.setenv(guard.LOCAL_DATA_ROOT_ENV, str(root))
    for uri in ("/etc/passwd", str(outside), f"file://{outside}", "escape.csv", f"{root}/escape.csv", f"file://{root}/escape.csv"):
        with pytest.raises(guard.DatasetSourceError, match="outside"):
            guard.check_dataset_uri(uri)


def test_paths_under_the_root_resolve_to_the_file(guard, tmp_path, monkeypatch):
    root = tmp_path / "data"
    (root / "sub").mkdir(parents=True)
    f = root / "sub" / "rows.csv"
    f.write_text("a,b\n1,2\n")
    monkeypatch.setenv(guard.LOCAL_DATA_ROOT_ENV, str(root))
    for uri in (str(f), f"file://{f}", "sub/rows.csv", "./sub/rows.csv", "sub/./rows.csv"):
        assert guard.check_dataset_uri(uri) == str(f.resolve()), uri


# resolve_http_source: redirects ------------------------------------------------------------

class _Head:
    """A fake ``requests.head`` scripted as {url: (status, headers)}; records every URL it is asked for."""

    def __init__(self, script):
        self.script, self.calls = script, []

    def __call__(self, url, allow_redirects, timeout):
        assert allow_redirects is False, "the guard must never let requests follow a redirect"
        self.calls.append(url)
        status, headers = self.script[url]
        return SimpleNamespace(status_code=status, headers=headers)


def test_a_redirect_to_an_internal_address_is_refused_before_it_is_followed(guard, dns, monkeypatch):
    head = _Head({"https://data.example.com/d.csv": (302, {"Location": "http://169.254.169.254/computeMetadata/v1/"})})
    monkeypatch.setattr(guard.requests, "head", head)
    with pytest.raises(guard.DatasetSourceError, match="non-public"):
        guard.resolve_http_source("https://data.example.com/d.csv")
    assert head.calls == ["https://data.example.com/d.csv"]


@pytest.mark.parametrize("location", ["file:///tmp/gcp_sa.json", "gs://bucket/x.csv", "ftp://data.example.com/x"])
def test_a_redirect_that_leaves_http_is_refused(guard, dns, monkeypatch, location):
    head = _Head({"https://data.example.com/d.csv": (307, {"Location": location})})
    monkeypatch.setattr(guard.requests, "head", head)
    with pytest.raises(guard.DatasetSourceError):
        guard.resolve_http_source("https://data.example.com/d.csv")
    assert len(head.calls) == 1


def test_public_redirects_are_followed_to_the_final_url(guard, dns, monkeypatch):
    head = _Head({
        "https://data.example.com/d.csv": (301, {"Location": "/v2/d.csv"}),
        "https://data.example.com/v2/d.csv": (302, {"Location": "https://cdn.example.net/d.csv"}),
        "https://cdn.example.net/d.csv": (200, {"Content-Length": "4096"}),
    })
    monkeypatch.setattr(guard.requests, "head", head)
    source = guard.resolve_dataset_source("https://data.example.com/d.csv")
    assert source == guard.DatasetSource("https://cdn.example.net/d.csv", 4096)


def test_too_many_redirects_is_refused(guard, dns, monkeypatch):
    script = {f"https://data.example.com/{i}": (302, {"Location": f"https://data.example.com/{i + 1}"}) for i in range(10)}
    monkeypatch.setattr(guard.requests, "head", _Head(script))
    with pytest.raises(guard.DatasetSourceError, match="redirects"):
        guard.resolve_http_source("https://data.example.com/0")


def test_an_unreachable_public_host_is_left_to_the_loader(guard, dns, monkeypatch):
    def boom(url, allow_redirects, timeout):
        raise guard.requests.ConnectionError("refused")
    monkeypatch.setattr(guard.requests, "head", boom)
    assert guard.resolve_dataset_source("https://data.example.com/d.csv") == guard.DatasetSource("https://data.example.com/d.csv", None)


# the endpoint -----------------------------------------------------------------------------

class _FakeInferencer:
    calls: list = []

    def inference_local(self, run_id, dataset_uri):
        _FakeInferencer.calls.append(("local", dataset_uri))
        return {"output_uri": "gs://out/predictions.csv", "rows": 1}

    def inference_on_ray(self, run_id, cfg, dataset_uri):
        _FakeInferencer.calls.append(("ray", dataset_uri))
        return {"output_uri": "gs://out/predictions.csv", "rows": 1}

    def predict(self, run_id, row):
        return {"prediction": 1}

    def predict_batch(self, run_id, rows):
        return [{"prediction": 1} for _ in rows]


@pytest.fixture(scope="module")
def server(guard):
    """The image's server.py with the model stubbed out (inference.py needs torch + MLflow)."""
    names = ("loader", "loader.url", "inference", "inference_service_server")
    saved = {k: sys.modules.get(k) for k in names}
    loader_pkg = ModuleType("loader")
    loader_pkg.__path__ = [str(IMAGE_DIR / "loader")]
    sys.modules["loader"] = loader_pkg
    _load("loader.url", IMAGE_DIR / "loader" / "url.py")
    fake_inference = ModuleType("inference")
    fake_inference.InferenceInterface = _FakeInferencer
    sys.modules["inference"] = fake_inference
    mod = _load("inference_service_server", IMAGE_DIR / "server.py")
    yield mod
    for k, v in saved.items():
        sys.modules.pop(k, None)
        if v is not None:
            sys.modules[k] = v


@pytest.fixture
def client(server, guard, dns, monkeypatch):
    from fastapi.testclient import TestClient

    _FakeInferencer.calls = []
    monkeypatch.setitem(sys.modules, "gcsfs", None)   # no cloud probe from get_file_size
    monkeypatch.setitem(sys.modules, "s3fs", None)
    monkeypatch.delenv(guard.LOCAL_DATA_ROOT_ENV, raising=False)
    # Not a context manager: the lifespan would import mlflow and write ./mlruns.
    return TestClient(server.app)


@pytest.fixture
def no_head(guard, monkeypatch):
    calls = []

    def record(url, **kwargs):
        calls.append(url)
        return SimpleNamespace(status_code=200, headers={"Content-Length": "10"})
    monkeypatch.setattr(guard.requests, "head", record)
    return calls


@pytest.mark.parametrize("uri", [
    "http://169.254.169.254/computeMetadata/v1/instance/service-accounts/default/token",
    "http://metadata.google.internal/computeMetadata/v1/",
    "http://localhost:8265/api/jobs/",
    "http://ray-head.ray.svc:8265/api/jobs/",
    "http://[::ffff:169.254.169.254]/",
])
def test_endpoint_refuses_internal_http_sources_without_a_request(client, no_head, uri):
    r = client.post("/inference", json={"dataset_uri": uri})
    assert r.status_code == 400, r.text
    assert "non-public" in r.json()["detail"]
    assert no_head == [], "the internal URL was requested"
    assert _FakeInferencer.calls == []


@pytest.mark.parametrize("uri", ["/tmp/gcp_sa.json", "/etc/passwd", "file:///etc/passwd", "../../etc/passwd"])
def test_endpoint_refuses_filesystem_sources_outside_the_root(client, server, monkeypatch, uri, tmp_path):
    r = client.post("/inference", json={"dataset_uri": uri})
    assert r.status_code == 400, r.text
    assert _FakeInferencer.calls == []
    # Also with a root configured: the path is still not under it.
    monkeypatch.setenv("INFERENCE_LOCAL_DATA_ROOT", str(tmp_path))
    r = client.post("/inference", json={"dataset_uri": uri})
    assert r.status_code == 400, r.text
    assert _FakeInferencer.calls == []


def test_endpoint_refusal_names_the_reason_not_the_path(client):
    r = client.post("/inference", json={"dataset_uri": "/tmp/gcp_sa.json"})
    assert r.status_code == 400
    assert r.json()["detail"].startswith("dataset_uri refused:")
    assert "gcp_sa" not in r.text


@pytest.mark.parametrize("uri", ["ftp://data.example.com/d.csv", "sqlite:////tmp/gcp_sa.json/t", "", None])
def test_endpoint_refuses_other_schemes_and_garbage(client, uri):
    r = client.post("/inference", json={"dataset_uri": uri})
    assert r.status_code == 400, r.text
    assert _FakeInferencer.calls == []


def test_endpoint_still_serves_object_store_sources(client):
    r = client.post("/inference", json={"dataset_uri": "gs://bucket/path/data.csv"})
    assert r.status_code == 200, r.text
    assert _FakeInferencer.calls == [("local", "gs://bucket/path/data.csv")]


def test_endpoint_still_serves_public_http_sources_at_their_final_url(client, guard, monkeypatch):
    head = _Head({
        "https://data.example.com/d.csv": (302, {"Location": "https://cdn.example.net/d.csv"}),
        "https://cdn.example.net/d.csv": (200, {"Content-Length": "4096"}),
    })
    monkeypatch.setattr(guard.requests, "head", head)
    r = client.post("/inference", json={"dataset_uri": "https://data.example.com/d.csv"})
    assert r.status_code == 200, r.text
    assert _FakeInferencer.calls == [("local", "https://cdn.example.net/d.csv")]


def test_endpoint_routes_a_large_public_http_source_to_ray(client, server, guard, monkeypatch):
    big = str(server.DATASET_SIZE_BYTES_THRESHOLD_FOR_RAY_TRAINING * 2)
    monkeypatch.setattr(guard.requests, "head", _Head({"https://data.example.com/big.csv": (200, {"Content-Length": big})}))
    r = client.post("/inference", json={"dataset_uri": "https://data.example.com/big.csv"})
    assert r.status_code == 200, r.text
    assert _FakeInferencer.calls == [("ray", "https://data.example.com/big.csv")]


def test_endpoint_still_serves_files_under_the_root(client, guard, tmp_path, monkeypatch):
    root = tmp_path / "data"
    root.mkdir()
    f = root / "rows.csv"
    f.write_text("a,b\n1,2\n")
    monkeypatch.setenv(guard.LOCAL_DATA_ROOT_ENV, str(root))
    for uri in (str(f), f"file://{f}", "rows.csv"):
        _FakeInferencer.calls = []
        r = client.post("/inference", json={"dataset_uri": uri})
        assert r.status_code == 200, (uri, r.text)
        assert _FakeInferencer.calls == [("local", str(f.resolve()))]


def test_endpoint_single_row_and_batch_inputs_are_untouched(client):
    assert client.post("/inference", json={"age": 3, "fare": "7.25"}).json() == {"prediction": 1}
    assert client.post("/inference", json=[{"age": 3}, {"age": 4}]).json() == [{"prediction": 1}, {"prediction": 1}]
