"""The app/mcp_server findings of the CodeQL run on the 1.0.0 tree (1.0.1).

Eleven alerts over multi_tenant_mcp_server.py and customer_dbs.py. The real
ones and what pins each:

* ReDoS on the Mongo pseudo-SQL grammar (`_SHOW_RE`, `_PSEUDO_SELECT_RE`):
  "select " plus 2,000 spaces held the worker nine seconds, cubic in the
  padding. The grammar now runs on whitespace-normalised text with no
  adjacent optional whitespace runs.
* The API key's first eight characters were logged on every request; the log
  now gets a SHA-256 fingerprint.
* /call_tool answered an unexpected failure with ``str(e)`` -- a driver's text
  can quote the DSN -- and turned its own 400s into 500s on the way.
* The onboarding test-connection probe interpolated the registered
  database_name into SQL; it is a bound parameter now.
* Connection-test replies (onboarding and MCP) carried the driver's text;
  they carry the exception class and a plain reason, the text goes to the
  log with URL credentials masked.

The by-design ones are hardened rather than argued with: a tenant's Mongo
spec is its query against its own database (that is the tool), but
server-side JavaScript and the two write stages are refused anywhere in it;
the SQL tool runs the tenant's SELECT (that is the tool), but one statement
per call.
"""

import hashlib
import json
import logging
import time
from types import SimpleNamespace
from unittest import mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.mcp_server.customer_dbs as cdb
import app.mcp_server.multi_tenant_mcp_server as srv
from app.mcp_server.credentials import connection_error_summary, redact_dsn

PW = "Sup3rS3cretPw"
DSN = f"postgresql://etl:{PW}@db.internal:5432/sales"
MONGO_DSN = f"mongodb://etl:{PW}@mongo.internal:27017/sales"


def _config(cid="cust_t", db_type="postgresql"):
    return srv.DatabaseConfig(
        customer_id=cid, connection_string=DSN, database_type=db_type,
        created_at="2026-11-29T00:00:00", api_key="ak_" + "0" * 32,
    )


def _mongo_db_stub():
    db = mock.MagicMock(name="db")
    db.list_collection_names.return_value = ["orders"]
    return db


def _as_tenant(fn, *args):
    token = srv.current_customer_id.set("cust_t")
    try:
        return fn(*args)
    finally:
        srv.current_customer_id.reset(token)


@pytest.fixture
def mcp(monkeypatch, tmp_path):
    monkeypatch.setattr(srv, "CUSTOMERS_FILE", str(tmp_path / "customers.json"))
    monkeypatch.setattr(srv, "_registry_cache", {"stat": None, "data": {}}, raising=False)
    monkeypatch.setattr(srv, "CUSTOMER_API_KEYS", {})
    monkeypatch.setattr(srv.db_manager, "engines", {})
    monkeypatch.setattr(srv.db_manager, "connection_configs", {"cust_t": _config()})
    monkeypatch.setattr(srv.db_manager, "mongo_clients", {}, raising=False)
    monkeypatch.setattr(srv.db_manager, "mongo_dbs", {}, raising=False)
    engine = mock.MagicMock(name="engine")
    srv.db_manager.engines["cust_t"] = engine
    srv.app.dependency_overrides[srv.get_current_customer] = lambda: "cust_t"
    try:
        yield SimpleNamespace(client=TestClient(srv.app), engine=engine)
    finally:
        srv.app.dependency_overrides.pop(srv.get_current_customer, None)


# ---- ReDoS: multi_tenant_mcp_server.py:260 / :265 ----------------------------

@pytest.mark.parametrize("sql", [
    "show tables" + " " * 40000 + "x",      # quadratic before: ~4 s
    "select " + " " * 2500 + "x",           # cubic before: ~17 s
    "select a from b " + " " * 15000 + "x",  # quadratic before: ~7 s
], ids=["show-padding", "select-no-from", "select-trailing"])
def test_pseudo_sql_parse_is_linear_on_pathological_whitespace(sql):
    db = _mongo_db_stub()
    t0 = time.perf_counter()
    out = srv._mongo_execute_query(_config(db_type="mongodb"), db, sql)
    assert time.perf_counter() - t0 < 1.0
    assert "error" in out
    db.__getitem__.assert_not_called()


def test_pseudo_sql_forms_still_parse():
    db = _mongo_db_stub()
    coll = db.__getitem__.return_value
    coll.find.return_value.limit.return_value.max_time_ms.return_value = []
    cfg = _config(db_type="mongodb")

    out = srv._mongo_execute_query(cfg, db, "  SELECT a, b\n FROM `orders`\tLIMIT 5 ; ")
    assert "error" not in out
    db.__getitem__.assert_called_with("orders")
    coll.find.assert_called_with({}, {"a": 1, "b": 1})
    coll.find.return_value.limit.assert_called_with(5)

    out = srv._mongo_execute_query(cfg, db, "show collections;")
    assert out["rows"] == [["orders"]]


# ---- NoSQL injection: multi_tenant_mcp_server.py:248 (by design; hardened) ----

@pytest.mark.parametrize("spec, cue", [
    ({"collection": "c", "filter": {"$where": "sleep(5000) || true"}}, "JavaScript"),
    ({"collection": "c", "pipeline": [{"$match": {"$expr": {"$function": {"body": "x", "args": [], "lang": "js"}}}}]},
     "JavaScript"),
    ({"collection": "c", "pipeline": [{"$group": {"_id": None, "v": {"$accumulator": {}}}}]}, "JavaScript"),
    ({"collection": "c", "pipeline": [{"$unionWith": {"coll": "d", "pipeline": [{"$merge": {"into": "e"}}]}}]},
     "Write stages"),
    ({"collection": "c", "pipeline": [{"$out": "e"}]}, "Write stages"),
    ({"collection": "c", "filter": ["not", "a", "filter"]}, "'filter' must be an object"),
    ({"collection": ["c"], "filter": {}}, "'collection' must be a string"),
], ids=["where", "function-nested", "accumulator", "merge-in-unionWith", "out", "filter-list", "collection-list"])
def test_mongo_spec_refuses_js_and_writes_anywhere(spec, cue):
    db = _mongo_db_stub()
    out = srv._mongo_execute_query(_config(db_type="mongodb"), db, json.dumps(spec))
    assert cue in out["error"]
    db.__getitem__.assert_not_called()


def test_mongo_spec_plain_find_still_runs():
    db = _mongo_db_stub()
    coll = db.__getitem__.return_value
    coll.find.return_value.sort.return_value.limit.return_value.max_time_ms.return_value = []
    spec = {"collection": "orders", "filter": {"total": {"$gt": 10}}, "sort": [["total", -1]], "limit": 3}
    out = srv._mongo_execute_query(_config(db_type="mongodb"), db, json.dumps(spec))
    assert "error" not in out
    coll.find.assert_called_with({"total": {"$gt": 10}}, None)


# ---- SQL from user input: multi_tenant_mcp_server.py:850 (by design; hardened) ----

def test_sql_query_refuses_a_second_statement(mcp):
    out = _as_tenant(srv.query, "SELECT 1; DROP TABLE sales")
    assert "one statement" in out["error"].lower()
    mcp.engine.connect.assert_not_called()


def test_sql_query_trailing_semicolon_is_a_terminator(mcp):
    out = _as_tenant(srv.query, "SELECT 1;")
    assert "error" not in out


# ---- Clear-text logging: multi_tenant_mcp_server.py:711 / :713 ---------------

def test_api_key_never_reaches_the_log(monkeypatch, caplog):
    key = "ak_" + hashlib.sha256(b"x").hexdigest()[:32]
    monkeypatch.setattr(srv, "CUSTOMER_API_KEYS", {
        "cust_t": srv.CustomerAPI(customer_id="cust_t", api_key=key, created_at="2026-11-29"),
    })
    caplog.set_level(logging.INFO, logger=srv.logger.name)
    assert srv.extract_customer_from_api_key(key) == "cust_t"
    assert srv.extract_customer_from_api_key("ak_" + "f" * 32) is None
    assert len(caplog.records) == 2
    for record in caplog.records:
        msg = record.getMessage()
        assert key[:8] not in msg and "ak_fffff" not in msg


# ---- Exception exposure: multi_tenant_mcp_server.py:1386 ---------------------

def test_call_tool_reply_carries_no_exception_text(mcp, monkeypatch, caplog):
    def boom(sql):
        raise RuntimeError(f"could not connect using {DSN}")

    monkeypatch.setattr(srv, "query", boom)
    caplog.set_level(logging.ERROR, logger=srv.logger.name)
    r = mcp.client.post("/call_tool", json={"params": {"name": "query", "arguments": {"sql": "SELECT 1"}}})
    assert r.status_code == 500
    assert PW not in r.text and "could not connect" not in r.text
    assert "query" in r.json()["detail"]
    logged = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "RuntimeError" in logged and "could not connect" in logged
    assert PW not in logged


def test_call_tool_keeps_its_400_for_a_missing_argument(mcp):
    r = mcp.client.post("/call_tool", json={"params": {"name": "query", "arguments": {}}})
    assert r.status_code == 400
    assert "sql" in r.json()["detail"]


def test_tool_errors_mask_dsn_credentials(mcp, monkeypatch):
    def bad_engine(customer_id):
        raise ValueError(f"Could not parse SQLAlchemy URL from string '{DSN}'")

    monkeypatch.setattr(srv.db_manager, "get_engine", bad_engine)
    for out in (_as_tenant(srv.query, "SELECT 1"), _as_tenant(srv.list_tables), _as_tenant(srv.describe_table, "t")):
        assert out["error"].startswith("ValueError: Could not parse")
        assert PW not in out["error"] and "etl:" not in out["error"]


# ---- SQL from user input: customer_dbs.py:405 --------------------------------

def test_table_count_probe_binds_the_schema_name(monkeypatch):
    seen = []

    class _Conn:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, stmt, params=None):
            seen.append((str(stmt), params))
            res = mock.MagicMock()
            res.fetchone.return_value = ("8.0.36", "shop", "etl")
            return res

    engine = mock.MagicMock()
    engine.connect.return_value = _Conn()
    monkeypatch.setattr(cdb, "create_engine", lambda *a, **k: engine)
    name = "shop' OR '1'='1"
    req = cdb.DatabaseConnectionRequest(
        customer_id="cust_t", customer_name="T", database_type="mysql", host="h", port=3306,
        database_name=name, username="etl", password=PW, contact_email="t@example.com",
    )
    out = cdb.DatabaseConnectionManager.test_database_connection(req)
    assert out["success"] is True
    probes = [(sql, params) for sql, params in seen if "information_schema.tables" in sql]
    assert len(probes) == 1
    sql, params = probes[0]
    assert name not in sql
    assert ":schema" in sql and params == {"schema": name}


# ---- Exception exposure: customer_dbs.py:872 / :918 --------------------------

def _onboarding(monkeypatch, db_type, connection_string):
    monkeypatch.setenv("MCP_SERVICE_TOKEN", "svc-token")
    records = {
        "cust_t": {
            "customer_id": "cust_t", "database_type": db_type, "connection_string": connection_string,
            "api_key": "ak_" + "0" * 32, "status": "active", "owner_user_id": "user_t",
        },
    }
    monkeypatch.setattr(cdb.customer_manager, "customers", records)
    # 2.0 reads the registry fresh from disk on every call; hand it the same
    # records in the clear so the test needs no sealing key on disk.
    monkeypatch.setattr(cdb.customer_manager, "_read_customers_file", lambda: dict(records))
    app = FastAPI()
    app.include_router(cdb.router)
    headers = {"X-Avaloka-Service-Token": "svc-token", "X-Avaloka-User": "user_t"}
    return TestClient(app), headers


def test_test_connection_reply_names_the_class_not_the_driver_text(monkeypatch, caplog):
    client, headers = _onboarding(monkeypatch, "postgresql", DSN)

    def bad_engine(*a, **k):
        raise Exception(f'(psycopg2.OperationalError) FATAL: password authentication failed for user "etl" at {DSN}')

    monkeypatch.setattr(cdb, "create_engine", bad_engine)
    caplog.set_level(logging.WARNING, logger=cdb.logger.name)
    r = client.post("/customers/cust_t/test-connection", headers=headers)
    assert r.status_code == 200
    ct = r.json()["connection_test"]
    assert ct["success"] is False
    assert ct["error"] == "Exception: authentication failed"
    assert PW not in r.text and "FATAL" not in r.text
    logged = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "FATAL" in logged and PW not in logged


def test_mongo_test_connection_reply_names_the_class_not_the_driver_text(monkeypatch):
    client, headers = _onboarding(monkeypatch, "mongodb", MONGO_DSN)
    monkeypatch.setattr(cdb, "_PYMONGO_AVAILABLE", True)

    def bad_client(*a, **k):
        raise Exception(f"Invalid URI scheme: {MONGO_DSN}")

    monkeypatch.setattr(cdb, "MongoClient", bad_client, raising=False)
    r = client.post("/customers/cust_t/test-connection", headers=headers)
    assert r.status_code == 200
    ct = r.json()["connection_test"]
    assert ct["success"] is False
    assert ct["error"] == "Exception: invalid connection string"
    assert PW not in r.text


def test_manager_connection_tests_do_not_echo_the_driver(monkeypatch):
    def bad_engine(*a, **k):
        raise Exception(f"Could not parse SQLAlchemy URL from string '{DSN}'")

    monkeypatch.setattr(cdb, "create_engine", bad_engine)
    monkeypatch.setattr(srv, "create_engine", bad_engine)
    req = cdb.DatabaseConnectionRequest(
        customer_id="cust_t", customer_name="T", database_type="postgresql", host="h", port=5432,
        database_name="sales", username="etl", password=PW, contact_email="t@example.com",
    )
    out = cdb.DatabaseConnectionManager.test_database_connection(req)
    assert out == {"success": False, "error": "Exception: invalid connection string", "error_type": "Exception"}

    conn = srv.DatabaseConnection(
        connection_name="cust_t", database_type="postgresql", host="h", port=5432,
        database_name="sales", username="etl", password=PW,
    )
    out = srv.db_manager.test_connection(conn)
    assert out == {"success": False, "error": "Exception: invalid connection string", "error_type": "Exception"}


# ---- the two helpers ---------------------------------------------------------

def test_redact_dsn_masks_every_userinfo():
    text = f"first {DSN} then mongodb+srv://u:p@ss@h/db?x=1 and nothing://host/db"
    out = redact_dsn(text)
    assert PW not in out and "p@ss" not in out
    assert out.count("://***@") == 2
    assert "nothing://host/db" in out
    assert redact_dsn(None) == ""


@pytest.mark.parametrize("message, reason", [
    ('FATAL: password authentication failed for user "etl"', "authentication failed"),
    ("Timed out connecting to db.internal:5432", "server unreachable"),
    ('database "sales" does not exist', "database not found"),
    ("No module named 'psycopg2'", "database driver not installed"),
    ("Could not parse SQLAlchemy URL from string 'postgresql://x'", "invalid connection string"),
    ("something nobody classified", "connection failed"),
])
def test_connection_error_summary_classifies_without_echoing(message, reason):
    out = connection_error_summary(RuntimeError(message))
    assert out == f"RuntimeError: {reason}"
