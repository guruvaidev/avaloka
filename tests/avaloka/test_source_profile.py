"""The source profile, on synthetic fixtures only."""

from __future__ import annotations

import json
import os

import pytest

from avaloka.data_agent.source_profile import (ProfileConfig, SourceProfile, TableInput,
                                               build_profile, cache_key, cached_profile,
                                               profile_through_queries, render_profile)

WORDS = "the parcel arrived late and the box was crushed on one corner today"


def _tables():
    stores = [{"store_ref": f"shop_{i}", "city": "Springfield" if i % 2 else "Riverton",
               "opened": f"2019-03-{i:02d}", "note": WORDS} for i in range(1, 21)]
    sales = [{"shop_ref": f" S-{i} ", "sold_on": f"March {i}, 2021", "amount": i * 1.5,
              "buyer_email": f"person{i}@example.com"} for i in range(1, 21)]
    counts = [{"n": i, "qty": i} for i in range(1, 21)]
    return [TableInput("crm", "stores", stores, row_count=20),
            TableInput("ledger", "sales", sales, row_count=20),
            TableInput("misc", "counts", counts)]


def _column(profile, table, name):
    t = next(t for t in profile.tables if t.table == table)
    return next(c for c in t.columns if c.name == name)


def test_free_text_dates_and_spacing_are_measured():
    profile = build_profile(_tables())
    assert _column(profile, "stores", "note").free_text
    assert not _column(profile, "stores", "city").free_text
    assert _column(profile, "stores", "opened").date_formats == ["YYYY-MM-DD (100%)"]
    assert _column(profile, "sales", "sold_on").date_formats == ["Month D, YYYY (100%)"]
    notes = " ".join(_column(profile, "sales", "shop_ref").notes)
    assert "leading or trailing spaces" in notes and "'S-'" in notes


def test_a_join_hidden_by_prefix_and_spaces_is_found_with_both_overlaps():
    profile = build_profile(_tables())
    join = next(j for j in profile.joins if {"crm.stores.store_ref", "ledger.sales.shop_ref"}
                == {j.left, j.right})
    assert join.overlap == 1.0 and join.raw_overlap == 0.0
    text = render_profile(profile, share_values=True)
    assert "only 0% as written" in text and "letter prefix" in text


def test_plain_counting_integers_are_not_offered_as_keys():
    profile = build_profile(_tables())
    assert not [j for j in profile.joins if "counts" in j.left + j.right]


def test_personal_values_are_not_shown_as_examples():
    profile = build_profile(_tables())
    assert _column(profile, "sales", "buyer_email").examples == []
    assert "example.com" not in render_profile(profile, share_values=True)
    assert _column(profile, "stores", "city").examples  # a plain column still has them


def test_examples_can_be_switched_off_altogether():
    profile = build_profile(_tables(), config=ProfileConfig(include_examples=False))
    assert all(not c.examples for t in profile.tables for c in t.columns)


def test_the_rendered_text_is_capped_and_keeps_the_join_keys():
    wide = [TableInput("db", f"t{i}", [{f"column_{j}": f"value {i} {j}" for j in range(40)}])
            for i in range(30)]
    config = ProfileConfig(max_chars=2000)
    profile = build_profile(_tables() + wide, config=config)
    text = render_profile(profile, config, share_values=True)
    assert len(text) <= 2000
    assert "Possible join keys" in text and "profile truncated" in text


def test_a_value_reader_widens_the_overlap_and_its_failure_falls_back():
    def reader(table, column, limit):
        if table.table == "stores":
            raise RuntimeError("cannot read")
        return None

    assert build_profile(_tables(), reader).joins == build_profile(_tables()).joins


def test_the_cache_builds_once_and_keys_on_the_state_of_the_source(tmp_path):
    built = []

    def build():
        built.append(1)
        return build_profile(_tables())

    key = cache_key(["crm", 20])
    first = cached_profile(key, build, tmp_path)
    second = cached_profile(key, build, tmp_path)
    assert len(built) == 1 and render_profile(first) == render_profile(second)
    assert cache_key(["crm", 21]) != key
    assert (tmp_path / f"{key}.json").stat().st_mode & 0o077 == 0
    assert isinstance(SourceProfile.from_dict(json.loads((tmp_path / f"{key}.json").read_text())),
                      SourceProfile)


# --- reading through a query transport, and reaching the agent ---------------------

def _transport(log):
    data = {"crm": {"stores": _tables()[0].rows}, "docs": {"sales": _tables()[1].rows}}

    def list_tables(source):
        return list(data[source])

    def query(source, text):
        log.append((source, text))
        if text.startswith("SELECT COUNT"):
            table = text.split('"')[1]
            return [{"n": len(data[source][table])}]
        if text.startswith("{"):
            request = json.loads(text)
            rows = [{"_id": 1, **r} for r in data[source][request["collection"]]]
            return rows[: request["limit"]]
        if "broken" in text:
            return None
        return data[source][text.split('FROM "')[1].split('"')[0]]

    return list_tables, query


def test_sql_and_document_sources_are_profiled_through_queries(tmp_path):
    log: list = []
    list_tables, query = _transport(log)
    sources = {"crm": "sqlite", "docs": "mongo"}
    profile = profile_through_queries(sources, list_tables, query, cache_dir=tmp_path)
    stores = next(t for t in profile.tables if t.table == "stores")
    sales = next(t for t in profile.tables if t.table == "sales")
    assert stores.row_count == 20 and sales.row_count is None
    assert "_id" not in [c.name for c in sales.columns]
    assert profile.joins and profile.joins[0].overlap == 1.0
    # a second run reads the counts again to key the cache, and no sample rows
    log.clear()
    profile_through_queries(sources, list_tables, query, cache_dir=tmp_path)
    assert [text for _, text in log] == ['SELECT COUNT(*) AS n FROM "stores"']


def test_a_source_that_cannot_be_read_is_left_out_not_raised():
    profile = profile_through_queries({"crm": "sqlite"}, lambda s: ["broken"], lambda s, t: None)
    assert profile.tables == [] and render_profile(profile) == ""


def test_the_agent_sees_the_profile_before_its_first_model_call():
    from avaloka.data_agent import DataMissionRequest, DataQueryMission
    from avaloka.data_agent.contracts import ToolRegistry

    seen = []

    class Provider:
        def complete(self, messages, tools, **kwargs):
            seen.append([m.get("content") for m in messages])
            raise RuntimeError("stop after the first call")

    class Tools(ToolRegistry):
        def specs(self):
            return []

    text = render_profile(build_profile(_tables()))
    DataQueryMission(Provider(), Tools()).run(DataMissionRequest(
        task_id="t", question="How many stores?", database_description="stores and sales",
        model="m", source_profile=text))
    assert text in seen[0]


def test_files_the_app_holds_are_profiled_and_an_unreadable_one_is_left_out(tmp_path):
    import pandas as pd

    from avaloka.data_agent.source_profile import profile_files

    stores, sales = tmp_path / "stores.csv", tmp_path / "sales.parquet"
    pd.DataFrame(_tables()[0].rows).to_csv(stores, index=False)
    pd.DataFrame(_tables()[1].rows).to_parquet(sales)
    bad = tmp_path / "bad.parquet"
    bad.write_bytes(b"not parquet")
    profile = profile_files({"stores": stores, "sales": sales, "bad": bad, "gone": tmp_path / "no.csv"})
    assert [t.table for t in profile.tables] == ["stores", "sales"]
    assert profile.joins and profile.joins[0].overlap == 1.0


def test_the_dab_adapter_reads_through_the_environment_tools_into_its_own_log(tmp_path, monkeypatch):
    """The adapter's hook, with the benchmark's tool modules stood in for."""
    import sys
    import types

    from scripts.avaloka_dab_agent import DABToolRegistry

    list_tables, query = _transport([])
    logs = []

    class Listing:
        def __init__(self, log_path, **kwargs):
            logs.append(log_path.name)

        def exec(self, args):
            return {"success": True, "result": list_tables(args["db_name"])}

    class Reading(Listing):
        def exec(self, args):
            return {"success": True, "result": query(args["db_name"], args["query"])}

    clients = {"crm": {"db_type": "sqlite"}, "docs": {"db_type": "mongo"}}
    modules = {
        "common_scaffold": {}, "common_scaffold.tools": {},
        "common_scaffold.tools.db_utils": {},
        "common_scaffold.tools.db_utils.db_config": {"load_db_clients": lambda path: clients},
        "common_scaffold.tools.ListDBTool": {"ListDBTool": Listing},
        "common_scaffold.tools.QueryDBTool": {"QueryDBTool": Reading},
    }
    for name, members in modules.items():
        module = types.ModuleType(name)
        module.__dict__.update(members)
        monkeypatch.setitem(sys.modules, name, module)

    text = DABToolRegistry.source_profile(None, tmp_path / "db_config.yaml", tmp_path, None)
    assert "Possible join keys" in text and "crm.stores" in text
    assert set(logs) == {"profile_calls.jsonl"}

    clients.clear()
    clients["broken"] = {}  # no db_type: the run goes on without a profile
    assert DABToolRegistry.source_profile(None, tmp_path / "db_config.yaml", tmp_path, None) == ""


# --- what may leave the machine ----------------------------------------------------

#: strings that exist only in the values of the synthetic tables
VALUES = ("Springfield", "parcel arrived", "S-1", "shop_1", "March", "Possible join keys")


def test_by_default_the_text_holds_names_types_and_counts_only():
    text = render_profile(build_profile(_tables()))
    assert "crm.stores (20 rows" in text and "city text" in text
    assert not [v for v in VALUES if v in text]
    full = render_profile(build_profile(_tables()), share_values=True)
    assert [v for v in VALUES if v in full] == list(VALUES)


def _files(tmp_path):
    import pandas as pd

    stores, sales = tmp_path / "stores.csv", tmp_path / "sales.csv"
    pd.DataFrame(_tables()[0].rows).to_csv(stores, index=False)
    pd.DataFrame(_tables()[1].rows).to_csv(sales, index=False)
    return [{"alias": "stores", "sample_data_location": str(stores)},
            {"alias": "sales", "sample_data_location": str(sales)}]


def _clear_providers(monkeypatch):
    for name in list(os.environ):
        if "PROVIDER" in name or name.endswith("_BASE_URL") or name == "OPENAI_API_BASE":
            monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize("env, allowed", [
    ({}, False),  # the default is a hosted provider
    ({"INFERENCE_PROVIDER": "openrouter"}, False),
    ({"INFERENCE_PROVIDER": "groq"}, False),
    ({"INFERENCE_PROVIDER": "openai", "INFERENCE_OPENAI_BASE_URL": "https://api.openai.com/v1"}, False),
    ({"INFERENCE_PROVIDER": "local", "INFERENCE_PROVIDER_CODING": "openrouter"}, False),
    ({"INFERENCE_PROVIDER": "local", "AVALOKA_NARRATOR_PROVIDER": "groq"}, False),
    ({"INFERENCE_PROVIDER": "local"}, True),
    ({"INFERENCE_PROVIDER": "openai", "INFERENCE_OPENAI_BASE_URL": "http://vllm:8000/v1"}, True),
])
def test_the_profile_is_added_only_when_every_model_is_local(monkeypatch, env, allowed):
    from app.core.source_profile_gate import every_model_is_local

    _clear_providers(monkeypatch)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    assert every_model_is_local() is allowed


@pytest.mark.parametrize("provider, shown", [("openrouter", False), ("local", True)])
def test_a_hosted_model_receives_nothing_new_from_the_planner_context(
        tmp_path, monkeypatch, provider, shown):
    server = pytest.importorskip("app.api.server")
    _clear_providers(monkeypatch)
    monkeypatch.setenv("INFERENCE_PROVIDER", provider)

    text = server._multi_dataset_profile(_files(tmp_path))
    assert bool(text) is shown
    assert not [v for v in VALUES if v in text]


def test_a_session_switched_from_local_to_hosted_replays_no_values(tmp_path, monkeypatch):
    """What a local turn stored in the session is what a later hosted turn is sent."""
    server = pytest.importorskip("app.api.server")
    _clear_providers(monkeypatch)
    monkeypatch.setenv("INFERENCE_PROVIDER", "local")
    stored = [server._multi_dataset_profile(_files(tmp_path))]
    assert "files.stores" in stored[0] and "city text" in stored[0]

    monkeypatch.setenv("INFERENCE_PROVIDER", "openrouter")
    received: list = []

    class HostedFake:
        def invoke(self, messages):
            received.extend(messages)

    HostedFake().invoke(stored + [server._multi_dataset_profile(_files(tmp_path))])
    assert received[1] == ""
    assert not [v for v in VALUES if v in "".join(received)]
