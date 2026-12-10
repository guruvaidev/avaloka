"""``AzureBlobStore`` builds every request URL from the account and container it
is given, and both arrive from a caller's ``storage_uri`` (``az://<account>/
<container>``, register-existing-storage and upload). CodeQL (1.0.0 release
scan, py/full-ssrf on ``ContainerClient.from_container_url``) is a false
positive as SSRF — the host is always ``<account>.blob.core.windows.net`` — but
nothing checked that the account was a bare label, so ``az://foo@bar/c`` produced
``https://foo@bar.blob.core.windows.net/c``. The store now accepts only Azure's
own names and refuses before any client is built.
"""
from __future__ import annotations

from unittest.mock import MagicMock

import pytest

pytest.importorskip("azure.storage.blob")

from app.core.storage import AzureBlobStore  # noqa: E402


@pytest.fixture
def built_urls(monkeypatch):
    import azure.storage.blob as blob

    urls = []

    def fake(url):
        urls.append(url)
        return MagicMock()
    monkeypatch.setattr(blob.ContainerClient, "from_container_url", staticmethod(fake))
    return urls


@pytest.mark.parametrize("account", ["foo@bar", "evil.com", "[::1]", "bar:8080", "a/b", "", "ABC", "ab", "a" * 25, "acct_1", "acct 1"])
def test_an_account_that_is_not_a_bare_label_is_refused(built_urls, account):
    with pytest.raises(ValueError, match="account"):
        AzureBlobStore(account, "cont", "pre", "sv=1")
    assert built_urls == []


@pytest.mark.parametrize("container", ["c/..", "../c", "Cont", "a", "", "cont?x=1", "a--b", "-cont", "cont-", "c" * 64])
def test_a_container_that_breaks_azure_naming_is_refused(built_urls, container):
    with pytest.raises(ValueError, match="container"):
        AzureBlobStore("acct123", container, "pre", "sv=1")
    assert built_urls == []


@pytest.mark.parametrize("account,container", [("acct123", "cont-1"), ("abc", "abc"), ("a" * 24, "c" * 63), ("acct", "$root"), ("acct", "$web")])
def test_valid_names_build_the_expected_container_url(built_urls, account, container):
    store = AzureBlobStore(account, container, "pre", "?sv=2024&sig=x")
    assert built_urls == [f"https://{account}.blob.core.windows.net/{container}?sv=2024&sig=x"]
    assert (store.account, store.container, store.prefix, store.sas) == (account, container, "pre", "?sv=2024&sig=x")
