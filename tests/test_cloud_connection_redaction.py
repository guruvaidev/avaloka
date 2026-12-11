import logging
import sys
import types

import pytest

from app.api import cloud_connections as cc


GCP_SA_KEY = (
    '{"type":"service_account","private_key":"-----BEGIN PRIVATE KEY-----\\n'
    'MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQ==\\n'
    '-----END PRIVATE KEY-----\\n"}'
)
AZURE_CONN_STR = (
    "DefaultEndpointsProtocol=https;AccountName=acct;"
    "AccountKey=abc123def456ghi789base64secretmaterial==;EndpointSuffix=core.windows.net"
)


# -------------------------
# redact_connection unit
# -------------------------

def test_masks_fields_the_old_list_missed():
    row = {
        "service_account_json": GCP_SA_KEY,
        "connection_string": AZURE_CONN_STR,
        "account_key": "Zm9vYmFyYmF6c2VjcmV0a2V5bWF0ZXJpYWw=",
        "sas_token": "?sv=2024-01-01&sig=SUPERSECRETSIGNATURE&se=2026",
    }
    safe = cc.redact_connection(row)
    for k, original in row.items():
        assert safe[k] != original, f"{k} was not masked"
        assert original not in str(safe[k])


def test_large_blobs_fully_masked():
    safe = cc.redact_connection(
        {"service_account_json": GCP_SA_KEY, "connection_string": AZURE_CONN_STR}
    )
    assert safe["service_account_json"] == "***masked***"
    assert safe["connection_string"] == "***masked***"


AWS_SECRET_KEY = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"  # 40 chars, like a real one
assert len(AWS_SECRET_KEY) == 40


@pytest.mark.parametrize(
    "field, value",
    [
        ("access_key", "AKIA1234567890XYZ"),
        ("secret_key", AWS_SECRET_KEY),
        ("session_token", "tok-abcdefgh"),
        ("account_key", "Zm9vYmFyYmF6c2VjcmV0a2V5bWF0ZXJpYWw="),
    ],
)
def test_no_characters_of_a_credential_survive_masking(field, value):
    # The mask used to keep the first and last four characters "for debugging".
    # An AWS secret access key is exactly 40 characters, so eight of them
    # reached the log on every connection lookup and bucket listing.
    masked = cc.redact_connection({field: value})[field]
    assert masked != value
    assert value[:4] not in masked
    assert value[-4:] not in masked
    assert masked == "***masked***"


def test_non_string_credentials_are_masked_too():
    # A service-account key that Supabase already parsed to a dict is still
    # the key; it must not pass through because it is not a str.
    sa = {"type": "service_account", "private_key": "-----BEGIN PRIVATE KEY-----\nMIIE"}
    safe = cc.redact_connection({"service_account_json": sa, "scopes": ["a", "b"]})
    assert safe["service_account_json"] == "***masked***"
    assert safe["scopes"] == ["a", "b"]


def test_empty_credential_stays_empty():
    assert cc.redact_connection({"secret_key": "", "sas": None}) == {"secret_key": "", "sas": None}


def test_non_secret_fields_untouched():
    row = {
        "provider": "gcs",
        "bucket_name": "my-bucket",
        "region": "us-east-1",
        "id": "conn-1",
        "user_id": "user-123",
    }
    assert cc.redact_connection(row) == row


def test_heuristic_masks_future_secret_columns():
    safe = cc.redact_connection(
        {"client_secret": "shhh-very-secret", "refresh_token": "rt-abcdef123456"}
    )
    assert safe["client_secret"] != "shhh-very-secret"
    assert safe["refresh_token"] != "rt-abcdef123456"


def test_redact_passthrough_non_dict():
    assert cc.redact_connection(None) is None
    assert cc.redact_connection("x") == "x"


def test_every_decrypted_credential_field_is_masked():
    # The finding's root cause was the mask list diverging from the decrypt list.
    for field in (
        "access_key",
        "secret_key",
        "session_token",
        "service_account_json",
        "connection_string",
        "account_key",
        "sas",
        "sas_token",
    ):
        assert cc._is_sensitive_field(field), field
        safe = cc.redact_connection({field: "some-real-credential-value-1234"})
        assert safe[field] != "some-real-credential-value-1234"


# -------------------------
# get_cloud_connection log leak regression
# -------------------------

def _install_fake_supabase(monkeypatch, row):
    class _Res:
        data = row

    class _Query:
        def select(self, *a, **k):
            return self

        def eq(self, *a, **k):
            return self

        def single(self):
            return self

        def execute(self):
            return _Res()

    class _Client:
        def table(self, *a, **k):
            return _Query()

    fake_mod = types.ModuleType("supabase")
    fake_mod.create_client = lambda url, key: _Client()
    monkeypatch.setitem(sys.modules, "supabase", fake_mod)


@pytest.mark.asyncio
async def test_get_cloud_connection_does_not_log_plaintext_secrets(monkeypatch, caplog):
    row = {
        "id": "conn-1",
        "provider": "gcs",
        "bucket_name": "my-bucket",
        "service_account_json": GCP_SA_KEY,
        "connection_string": AZURE_CONN_STR,
        "account_key": "Zm9vYmFyc2VjcmV0a2V5",
        "secret_key": AWS_SECRET_KEY,
    }
    _install_fake_supabase(monkeypatch, dict(row))
    monkeypatch.setattr(cc, "SUPABASE_URL", "https://example.supabase.co", raising=False)
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "role-key")

    with caplog.at_level(logging.INFO, logger="avaloka"):
        conn = await cc.get_cloud_connection("conn-1")

    # Caller still gets the real decrypted values.
    assert conn["service_account_json"] == GCP_SA_KEY
    assert conn["connection_string"] == AZURE_CONN_STR

    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert "BEGIN PRIVATE KEY" not in logged
    assert "MIIEvQIBADANBgkqhkiG9w0" not in logged
    assert "AccountKey=abc123def456" not in logged
    assert "Zm9vYmFyc2VjcmV0a2V5" not in logged
    assert AWS_SECRET_KEY[:4] not in logged
    assert AWS_SECRET_KEY[-4:] not in logged
    assert "***masked***" in logged
