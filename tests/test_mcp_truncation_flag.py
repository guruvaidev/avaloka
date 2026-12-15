"""A capped query result says it was capped, and how many rows there were when known."""
import json
from unittest import mock

import app.mcp_server.multi_tenant_mcp_server as srv


def _config(db_type="mongodb", max_rows=3):
    return srv.DatabaseConfig(customer_id="c", connection_string="x://u:p@h/db", database_type=db_type,
                              created_at="2026-01-01T00:00:00", api_key="k" * 35, max_rows=max_rows)


class _Cursor:
    def __init__(self, docs):
        self.docs = docs

    def sort(self, *_):
        return self

    def limit(self, n):
        return _Cursor(self.docs[:n])

    def max_time_ms(self, *_):
        return self

    def __iter__(self):
        return iter(self.docs)


def _db(n):
    docs = [{"i": i} for i in range(n)]
    coll = mock.MagicMock()
    coll.find.side_effect = lambda *a, **k: _Cursor(docs)
    coll.aggregate.side_effect = lambda *a, **k: _Cursor(docs)
    coll.count_documents.return_value = n
    db = mock.MagicMock()
    db.__getitem__.return_value = coll
    return db


def _run(query, n, **kw):
    return srv._mongo_execute_query(_config(**kw), _db(n), query)["meta"]


def test_a_capped_find_is_flagged_with_the_total():
    meta = _run(json.dumps({"collection": "c"}), 10)
    assert (meta["row_count"], meta["truncated"], meta["total_rows"]) == (3, True, 10)


def test_a_capped_pipeline_is_flagged_with_the_total():
    meta = _run(json.dumps({"collection": "c", "pipeline": [{"$match": {}}]}), 10)
    assert (meta["row_count"], meta["truncated"], meta["total_rows"]) == (3, True, 10)


def test_a_capped_pseudo_select_is_flagged():
    meta = _run("SELECT * FROM c", 10)
    assert (meta["truncated"], meta["total_rows"]) == (True, 10)


def test_a_whole_result_and_a_limit_the_caller_chose_are_not_truncation():
    meta = _run(json.dumps({"collection": "c"}), 2)
    assert (meta["truncated"], meta["total_rows"]) == (False, 2)
    meta = _run(json.dumps({"collection": "c", "limit": 2}), 10)
    assert (meta["row_count"], meta["truncated"]) == (2, False)


def test_sql_reads_one_past_the_cap_to_know():
    cfg = _config("postgresql")
    rows, truncated = srv._cap_rows([[i] for i in range(4)], cfg.max_rows)
    assert len(rows) == 3 and truncated
    rows, truncated = srv._cap_rows([[1]], cfg.max_rows)
    assert len(rows) == 1 and not truncated
    assert srv._wrap_with_limit("SELECT a FROM t", cfg.max_rows + 1, "postgresql").endswith("LIMIT 4")
