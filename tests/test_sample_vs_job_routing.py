"""A file that fits the live budget is read whole; a bigger one is sampled out
loud, with its true size; a big one is offered as a background job.

The owner's session: a 50,000-row CSV, a "Quick Sample" run, and an answer
that said "computed on a 500-row sample of the 50,000-row file". Two things
were wrong at once. The run read a 500-row stand-in (the preview cap,
PREVIEW_RESPONSE_ROWS) where the whole file was a few MB, and the disclosure
counted the preview rows, not the rows the run read.

The data here is synthetic: a taxi-trip shaped table made locally, nothing of
a customer's.
"""
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from langchain_core.messages import AIMessage

import app.api.server as server
from app.api.server import FIDELITY_QUICK

try:  # tests/ as a package, or tests/ on sys.path
    from tests.server_harness import (  # noqa: F401
        FakeGraph, SESSIONS, client, make_auth_headers, _do_upload, _quiet_send,
    )
except ImportError:  # pragma: no cover
    from server_harness import (  # noqa: F401
        FakeGraph, SESSIONS, client, make_auth_headers, _do_upload, _quiet_send,
    )

QUESTION = "How do tip amounts differ by payment type and time of day?"


def _trips(n: int, seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    start = pd.Timestamp("2015-01-01")
    pickups = start + pd.to_timedelta(rng.integers(0, 31 * 86400, n), unit="s")
    return pd.DataFrame({
        "tpep_pickup_datetime": pickups.strftime("%Y-%m-%d %H:%M:%S"),
        "payment_type": rng.integers(1, 5, n),
        "tip_amount": np.round(rng.gamma(2.0, 1.2, n), 2),
    })


def _write(df: pd.DataFrame, path: Path) -> Path:
    df.to_csv(path, index=False)
    return path


class _RecordingGraph(FakeGraph):
    """Writes the output a run produces and remembers which file it was pointed at."""

    def __init__(self):
        self.seen = None

    def invoke(self, state_in, config=None):
        self.seen = {"data_source_location": state_in.get("data_source_location"),
                     "execution_mode": state_in.get("execution_mode")}
        Path(state_in["output_location"]).write_text("payment_type,tip\n1,2.0\n2,0.1\n", encoding="utf-8")
        return {
            "messages": state_in["messages"] + [AIMessage(content="Card tips average 2.0; cash 0.1.")],
            "execution_result": {"status": "success", "stdout": "done"},
            "ready_to_code": True,
            "coder_definition": {"code": "print(1)"},
            "visualization_config": {},
            "visualization_status": "",
        }


def _quick_session(client, monkeypatch, tmp_path, *, work_rows, sample_rows, preview_rows=500,
                   user="lane-user", **sess_extra):
    """An uploaded dataset whose session is on Quick Sample, as the owner's was.

    ``work_rows`` is the whole file on disk; ``sample_rows`` is what
    sample_input.csv (the Quick Sample's input) holds; ``preview_rows`` is the
    capped copy the session keeps for the UI.
    """
    _quiet_send(monkeypatch)
    graph = _RecordingGraph()
    monkeypatch.setattr(server, "GRAPH", graph, raising=False)
    upload = _do_upload(client, user_id=user)
    sess = SESSIONS[upload["session_id"]]
    full = _trips(work_rows)
    work = _write(full, tmp_path / "trips_full.csv")
    sample = _write(full.head(sample_rows), tmp_path / "sample_input.csv")
    sess.update(
        work_local_input=str(work),
        sample_local_input=str(sample),
        uploaded_csv_preview=full.head(preview_rows).to_dict("records"),
        file_size_bytes=work.stat().st_size,
        sample_status="quick_sample",
        analysis_fidelity=FIDELITY_QUICK,
        fidelity_prompt_shown=True,
        requires_fidelity_choice=False,
        total_rows_exact=work_rows,
        **sess_extra,
    )
    sess.pop("portfolio_samples", None)
    sess.pop("available_samples", None)
    return upload, sess, graph, work, sample


def _ask(client, upload, user="lane-user"):
    body = {"content": QUESTION, "metadata": {"dataset_id": upload["dataset_id"]}}
    r = client.post(f"/threads/{upload['thread_id']}/messages", json=body,
                    headers=make_auth_headers(user))
    assert r.status_code == 200, r.text
    return r.json()


def _text(resp_json) -> str:
    return [m for m in resp_json["messages"] if m["role"] == "assistant"][-1]["content"]


# --------------------------------------------------------------------------- #
# Lane 1: small enough to read whole
# --------------------------------------------------------------------------- #

def test_a_50k_row_file_on_quick_sample_runs_on_the_whole_file(client, monkeypatch, tmp_path):
    upload, _sess, graph, work, sample = _quick_session(
        client, monkeypatch, tmp_path, work_rows=50_000, sample_rows=500)

    resp = _ask(client, upload)

    assert Path(graph.seen["data_source_location"]) == work, graph.seen
    assert Path(graph.seen["data_source_location"]) != sample
    text = _text(resp)
    assert "row sample" not in text, text
    ctx = resp["execution_context"]
    assert ctx["is_sampled"] is False
    assert ctx["rows_analyzed"] == 50_000


def test_an_explicit_quick_sample_request_is_still_honoured(client, monkeypatch, tmp_path):
    upload, _sess, graph, work, sample = _quick_session(
        client, monkeypatch, tmp_path, work_rows=20_000, sample_rows=500)
    monkeypatch.setattr(server, "_parse_fidelity_from_text",
                        lambda t: FIDELITY_QUICK, raising=False)

    _ask(client, upload)

    assert Path(graph.seen["data_source_location"]) == sample


def test_a_wiped_work_file_is_not_replaced_by_the_preview(client, monkeypatch, tmp_path):
    # TMP_ROOT wiped: the full file is gone and sample_input.csv is rebuilt from the
    # 500 preview rows. A small file must not be analysed on that.
    upload, sess, graph, work, sample = _quick_session(
        client, monkeypatch, tmp_path, work_rows=50_000, sample_rows=500)
    work.unlink()
    sample.unlink()

    def _gone(*a, **k):
        raise RuntimeError("object store unreachable")
    monkeypatch.setattr(server, "_store_and_key_from_uri", _gone, raising=False)

    resp = _ask(client, upload)

    ran_on = Path(graph.seen["data_source_location"])
    rows = len(pd.read_csv(ran_on)) if ran_on.exists() else 0
    text = _text(resp)
    # Either the whole file came back, or the answer says exactly how many rows it read.
    assert rows == 50_000 or f"{rows:,}-row sample" in text, (rows, text)


# --------------------------------------------------------------------------- #
# Lane 2: sampled, and said plainly
# --------------------------------------------------------------------------- #

@pytest.fixture(scope="module")
def million_rows(tmp_path_factory):
    d = tmp_path_factory.mktemp("million")
    return _write(_trips(1_000_000), d / "trips_1m.csv")


def test_the_sampled_lane_names_true_size_and_true_sample(client, monkeypatch, tmp_path, million_rows):
    upload, sess, graph, work, sample = _quick_session(
        client, monkeypatch, tmp_path, work_rows=5_000, sample_rows=5_000)
    sess.update(work_local_input=str(million_rows), file_size_bytes=million_rows.stat().st_size,
                total_rows_exact=1_000_000)

    resp = _ask(client, upload)

    assert Path(graph.seen["data_source_location"]) == sample
    text = _text(resp)
    assert "5,000-row sample" in text, text           # rows the run read, not the 500 preview
    assert "500-row" not in text
    assert "1,000,000" in text                         # the file's true size
    assert "run this on the entire dataset" in text
    ctx = resp["execution_context"]
    assert (ctx["rows_analyzed"], ctx["total_rows"], ctx["is_sampled"]) == (5_000, 1_000_000, True)


# --------------------------------------------------------------------------- #
# Lane 3: big, offered as a background job
# --------------------------------------------------------------------------- #

def test_a_big_file_offers_the_background_job_and_the_notification(client, monkeypatch, tmp_path):
    # A 1.9 GB object whose quick sampler saw its first 50,000 rows: those 50,000 are
    # the head, not the file. The row total is an estimate from bytes.
    upload, sess, graph, work, sample = _quick_session(
        client, monkeypatch, tmp_path, work_rows=3_000, sample_rows=3_000)
    big = int(1.9 * 1024 ** 3)
    sess.update(
        file_size_bytes=big, total_rows_exact=None,
        data_source_location="gs://bucket/uploads/trips.csv", object_name="uploads/trips.csv",
        connection_id="conn-1",
        sample_statistics={"data_shape": {"rows": 50_000, "columns": 3},
                           "bytes_per_row": 150.0, "estimated_full_bytes": 50_000 * 150},
    )

    resp = _ask(client, upload)

    text = _text(resp)
    assert "3,000-row sample" in text, text
    assert "50,000-row file" not in text
    assert "1.90 GB" in text and "at least about" in text, text
    assert "background job" in text and "notif" in text.lower(), text
    ctx = resp["execution_context"]
    assert ctx["rows_analyzed"] == 3_000
    assert ctx["is_sampled"] is True


# --------------------------------------------------------------------------- #
# Pure pieces
# --------------------------------------------------------------------------- #

def test_the_note_for_a_head_only_file_does_not_call_the_head_the_file():
    note = server._sample_fidelity_note(
        FIDELITY_QUICK, [{"a": 1}] * 500, None, total_rows=None,
        sample_n=50_000, file_bytes=int(1.9 * 1024 ** 3), estimated_total_rows=12_700_000,
        background_job=True)
    assert "50,000-row sample" in note
    assert "12,700,000" in note and "estimated" in note
    assert "background job" in note


def test_lane_follows_true_size_not_the_stored_label(tmp_path):
    from app.api import analysis_lane as al
    assert al.lane_for_session({"file_size_bytes": 4_000_000}, 50_000) is al.Lane.ONLINE
    assert al.lane_for_session({"file_size_bytes": 60_000_000}, 1_000_000) is al.Lane.SAMPLED_ONLINE
    assert al.lane_for_session({"file_size_bytes": 2 * 1024 ** 3}, None) is al.Lane.BATCH
    # No size signal at all: never promise a full live run.
    assert al.lane_for_session({}, None) is al.Lane.SAMPLED_ONLINE


def test_rows_in_local_csv_counts_data_rows(tmp_path):
    from app.api import analysis_lane as al
    p = _write(_trips(1234), tmp_path / "sample_input.csv")
    assert al.rows_in_local_csv(p) == 1234
    assert al.rows_in_local_csv(tmp_path / "missing.csv") is None
    assert al.is_stand_in(p) and not al.is_stand_in(tmp_path / "trips_full.csv")


def test_a_sampled_turn_with_unknown_total_is_not_called_the_whole_file():
    from app.api.ui_contract import build_execution_context
    ctx = build_execution_context(FIDELITY_QUICK, None, rows_analyzed=3_000, total_rows=None, sampled=True)
    assert ctx["is_sampled"] is True
    from app.api import chat_voice
    prompts = {p["step"]: p for p in chat_voice.prompts_after_turn(
        {}, question=QUESTION, execution_context=ctx)}
    text = json.dumps(prompts["sampling"])
    assert "all 3,000 rows" not in text and "whole file" not in text, text
    assert "3,000 rows" in text
