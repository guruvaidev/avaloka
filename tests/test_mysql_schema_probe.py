"""The credentials route's first-table probe binds the schema name.

For a MySQL or MariaDB connection the route reads the database name out of
the connection string's path and looked up its first table with the name
pasted into the statement between quotes. A name with a quote in it ended
the literal, so the statement the server ran was the caller's, not ours --
and a legitimate name with an apostrophe broke the probe. The name is now a
bound parameter.
"""
import asyncio
import hashlib
import secrets

import pytest

import app.mcp_server.customer_dbs as cdb

class _Rows:
    def fetchone(self):
        return ("orders",)


class _Conn:
    def __init__(self, log):
        self._log = log

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, clause, params=None):
        self._log.append((str(clause), dict(params or {})))
        return _Rows()


class _Engine:
    def __init__(self, log):
        self._log = log

    def connect(self):
        return _Conn(self._log)

    def dispose(self):
        pass


@pytest.fixture
def probe(monkeypatch):
    import app.api.cloud_connections as cc
    key = secrets.token_hex(16)
    monkeypatch.setattr(cc, "DB_ENCRYPTION_KEY", key, raising=False)
    monkeypatch.setattr(cc, "_AESGCM_KEY", hashlib.sha256(key.encode()).digest(), raising=False)
    log = []
    monkeypatch.setattr(cdb, "create_engine", lambda *a, **k: _Engine(log))

    def run(database, db_type="mysql"):
        customer = {"connection_string": f"mysql+pymysql://u:p@db.example:3306/{database}",
                    "database_type": db_type}
        out = asyncio.run(cdb.get_customer_credentials("c1", _caller=None, customer=customer))
        return out, log
    return run


@pytest.mark.parametrize("db_type", ["mysql", "mariadb"])
@pytest.mark.parametrize("name", ["shop", "x' OR '1'='1", "a'; DROP TABLE t; --", "it's"])
def test_the_schema_name_is_a_bound_parameter(probe, db_type, name):
    out, log = probe(name, db_type)
    assert out["table"] == "orders"
    assert len(log) == 1
    sql, params = log[0]
    assert "table_schema = :schema" in sql
    assert params == {"schema": name}
    assert name not in sql, "the name must not be part of the statement text"
