"""POST/GET /api/instant: one question about one upload (app/api/instant.py).

The router is mounted on a bare app with a stub user and dataset lookup, so
these tests need the recipe libraries (DuckDB, SciPy, statsmodels) and not the
whole server.
"""

from __future__ import annotations

import json
import re

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("duckdb")
pytest.importorskip("scipy")
pytest.importorskip("statsmodels")
from fastapi import FastAPI, Request  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.api import instant  # noqa: E402


@pytest.fixture()
def client(tmp_path, monkeypatch):
    from app.services.storage_service import LocalBlobStore
    shared = LocalBlobStore(tmp_path / "blobs")
    rng = np.random.default_rng(3)
    n = 300
    pd.DataFrame({
        "region": rng.choice(["north", "south", "east"], n),
        "date": pd.date_range("2024-01-01", periods=n, freq="D").strftime("%Y-%m-%d"),
        "revenue": np.round(rng.lognormal(4, 0.5, n), 2),
        "units": rng.integers(1, 20, n),
    }).to_csv(tmp_path / "sales.csv", index=False)
    pd.DataFrame({"a": ["x", "y", "z"] * 20}).to_csv(tmp_path / "words.csv", index=False)
    datasets = {("ds-sales", "alice"): str(tmp_path / "sales.csv"), ("ds-words", "alice"): str(tmp_path / "words.csv")}

    def who(request: Request):
        return request.headers.get("x-user") or None

    async def path(dataset_id, user_id):
        return datasets.get((dataset_id, user_id))

    app = FastAPI()
    app.include_router(instant.build_router(who, path, intent_client=lambda: None, blob_store=lambda: shared))
    return TestClient(app)


def _ask(client, question, *, user="alice", dataset="ds-sales", clarify=None):
    body = {"dataset_id": dataset, "question": question}
    if clarify:
        body["clarify"] = clarify
    return client.post("/api/instant", json=body, headers={"x-user": user})


def test_a_trend_question_gives_a_verified_report_with_downloads(client):
    r = _ask(client, "how does revenue trend by month?")
    assert r.status_code == 200, r.text
    ready = r.json()
    assert ready["status"] == "ready" and ready["recipe"] == "trend"
    run = client.get(f"/api/instant/{ready['run_id']}", headers={"x-user": "alice"}).json()
    assert run["verdict"] in ("pass", "qualified")
    assert run["report"]["provenance"]["verifier"]["passed"] is True
    assert run["export_url"].endswith("/export.html") and run["markdown_url"].endswith("/report.md")
    for url, kind in ((run["export_url"], "text/html"), (run["markdown_url"], "text/markdown")):
        got = client.get(url, headers={"x-user": "alice"})
        assert got.status_code == 200 and got.headers["content-type"].startswith(kind)
    assert "<html" in client.get(run["export_url"], headers={"x-user": "alice"}).text.lower()
    if run.get("notebook_url"):
        nb = client.get(run["notebook_url"], headers={"x-user": "alice"})
        assert nb.status_code == 200 and json.loads(nb.content)["nbformat"] == 4


def test_the_report_text_has_no_unfilled_placeholder(client):
    ready = _ask(client, "how does revenue trend by month?").json()
    html = client.get(f"/api/instant/{ready['run_id']}/export.html", headers={"x-user": "alice"}).text
    # The report's own JSON rides in a <script> for the page's charts; what a reader sees is outside it.
    visible = re.sub(r"<script.*?</script>", "", html, flags=re.S)
    assert "{f1}" not in visible and "{f2}" not in visible
    assert "periods" in visible


def test_a_question_with_two_candidate_columns_asks_one_back_and_the_answer_runs(client):
    first = _ask(client, "how does it trend over time?").json()
    run = client.get(f"/api/instant/{first['run_id']}", headers={"x-user": "alice"}).json()
    assert run["verdict"] == "ask"
    assert run["ask"]["parameter"] and run["ask"]["options"] and "report" not in run
    again = _ask(client, "how does it trend over time?",
                 clarify={"parameter": run["ask"]["parameter"], "option": run["ask"]["options"][0]}).json()
    done = client.get(f"/api/instant/{again['run_id']}", headers={"x-user": "alice"}).json()
    assert done["verdict"] in ("pass", "qualified")


def test_a_question_no_recipe_fits_is_refused_in_plain_words_with_no_report(client):
    ready = _ask(client, "tell me a joke").json()
    run = client.get(f"/api/instant/{ready['run_id']}", headers={"x-user": "alice"}).json()
    assert run["verdict"] == "refuse" and run["refusal"]["reason"] == "unsupported_question"
    assert run["refusal"]["text"] and "report" not in run and "export_url" not in run
    assert client.get(f"/api/instant/{ready['run_id']}/export.html", headers={"x-user": "alice"}).status_code == 404


def test_data_that_cannot_support_the_analysis_is_refused_not_guessed(client):
    ready = _ask(client, "how does it trend over time?", dataset="ds-words").json()
    run = client.get(f"/api/instant/{ready['run_id']}", headers={"x-user": "alice"}).json()
    assert run["verdict"] == "refuse" and "report" not in run


def test_nobody_else_can_read_or_download_a_run(client):
    run_id = _ask(client, "how does revenue trend by month?").json()["run_id"]
    for suffix in ("", "/export.html", "/report.md", "/notebook.ipynb"):
        assert client.get(f"/api/instant/{run_id}{suffix}", headers={"x-user": "mallory"}).status_code == 404


def test_someone_elses_dataset_looks_the_same_as_a_missing_one(client):
    assert _ask(client, "how does revenue trend?", user="mallory").status_code == 404
    assert _ask(client, "how does revenue trend?", dataset="nope").status_code == 404


def test_an_anonymous_caller_is_refused(client):
    assert client.post("/api/instant", json={"dataset_id": "ds-sales", "question": "x"}).status_code == 401
    assert client.get("/api/instant/" + "a" * 32).status_code == 401


def test_a_run_id_is_never_a_path(client):
    for bad in ("..%2F..%2Fetc", "x" * 32, "A" * 32):
        assert client.get(f"/api/instant/{bad}", headers={"x-user": "alice"}).status_code == 404


def test_an_empty_or_oversized_question_is_rejected(client):
    assert _ask(client, "   ").status_code in (404, 422)
    assert _ask(client, "x" * 1001).status_code == 422


def test_a_hosted_provider_is_never_asked_to_choose_a_recipe(monkeypatch):
    from app.core import inference
    monkeypatch.setenv("INFERENCE_PROVIDER", "openrouter")
    monkeypatch.setattr(inference, "build_chat_model", lambda **k: pytest.fail("a hosted model was built"))
    assert instant.default_intent_client() is None


def test_the_server_mounts_the_instant_routes():
    from app.api.server import app
    # openapi(), not app.routes: this FastAPI keeps an included router as one entry.
    paths = set(app.openapi()["paths"])
    assert "/api/instant" in paths and "/api/instant/{run_id}" in paths


def test_a_run_written_by_one_process_is_read_by_another(tmp_path):
    """The API runs as several pods: two routers that share only the blob store."""
    from app.services.storage_service import LocalBlobStore
    rng = np.random.default_rng(3)
    csv = tmp_path / "s.csv"
    # 400 days: enough whole months that a trend still has a series once its partial edge months are dropped
    pd.DataFrame({"date": pd.date_range("2024-01-01", periods=400, freq="D").strftime("%Y-%m-%d"),
                  "revenue": np.round(rng.lognormal(4, 0.5, 400), 2)}).to_csv(csv, index=False)

    async def path(dataset_id, user_id):
        return str(csv)

    def pod():  # its own router and its own store object over the one shared bucket
        app = FastAPI()
        app.include_router(instant.build_router(lambda r: r.headers.get("x-user"), path,
                                                intent_client=lambda: None,
                                                blob_store=lambda: LocalBlobStore(tmp_path / "bucket")))
        return TestClient(app)

    a, b = pod(), pod()
    ready = a.post("/api/instant", json={"dataset_id": "d", "question": "how does revenue trend by month?"},
                   headers={"x-user": "alice"}).json()
    run = b.get(f"/api/instant/{ready['run_id']}", headers={"x-user": "alice"})
    assert run.status_code == 200 and run.json()["report"]
    assert b.get(f"/api/instant/{ready['run_id']}/export.html", headers={"x-user": "alice"}).status_code == 200
    assert b.get(f"/api/instant/{ready['run_id']}", headers={"x-user": "mallory"}).status_code == 404


def test_without_a_blob_store_the_default_is_a_local_directory(tmp_path, monkeypatch):
    from app.services import storage_service
    monkeypatch.setattr(storage_service, "blob_store", None)
    monkeypatch.setenv("AVALOKA_INSTANT_DIR", str(tmp_path / "dev"))
    instant._put(instant._default_store(), "instant/x/a.json", b"{}")
    assert instant._get(instant._default_store(), "instant/x/a.json") == b"{}"
    assert instant._get(instant._default_store(), "instant/x/none.json") is None


def test_instant_asks_no_hosted_provider_even_when_keys_are_set(monkeypatch):
    """The egress rule for the one model call Instant Analysis makes: a hosted provider is never
    built, so nothing (question, column names) can leave the cluster; a local one is."""
    from app.core import inference
    built = []
    monkeypatch.setattr(inference, "build_chat_model", lambda **k: built.append(k) or object())
    for provider in ("openrouter", "groq", "openai"):
        monkeypatch.setenv("INFERENCE_PROVIDER", provider)
        assert instant.default_intent_client() is None
    assert built == []
    monkeypatch.setenv("INFERENCE_PROVIDER", "local")
    assert instant.default_intent_client() is not None and built[0]["agent"] == "INSTANT"
    monkeypatch.setenv("AVALOKA_INSTANT_INTENT_MODEL", "off")
    assert instant.default_intent_client() is None
