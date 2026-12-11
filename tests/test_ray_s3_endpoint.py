"""A Ray job on a SeaweedFS or MinIO connection must use that endpoint.

Each job reads its source and writes its results beside it, and the app reads
the results back: all three go to the connection's store. AWS S3 connections
carry no endpoint and must be handled as before.
"""

from __future__ import annotations

import asyncio

import pytest

from app.infra.k8s_secrets import cloud_secret_env, s3_storage_options
from app.infra.rayjob_submitter import _build_creds

ENDPOINT = "http://seaweedfs:8333"
AWS = {"provider": "aws", "access_key": "k", "secret_key": "s", "region": "eu-west-1", "bucket_name": "b"}
OWN = {**AWS, "endpoint_url": ENDPOINT}
NAMES = ("AWS_ENDPOINT_URL", "AWS_ENDPOINT_URL_S3", "S3_ENDPOINT_URL")


@pytest.mark.parametrize("field", ["endpoint_url", "custom_endpoint_url"])
def test_the_job_secret_carries_the_connections_endpoint(field):
    env = cloud_secret_env("s3", {**AWS, field: ENDPOINT})
    assert [env.get(n) for n in NAMES] == [ENDPOINT] * 3
    assert [env.get(n) for n in NAMES] == [cloud_secret_env("s3", _build_creds("s3", {**AWS, field: ENDPOINT})).get(n) for n in NAMES]


@pytest.mark.parametrize("endpoint", [None, "", "  "])
def test_an_aws_connection_is_unchanged(endpoint):
    conn = {**AWS, "endpoint_url": endpoint}
    assert cloud_secret_env("s3", conn) == {
        "AWS_ACCESS_KEY_ID": "k", "AWS_SECRET_ACCESS_KEY": "s", "AWS_DEFAULT_REGION": "eu-west-1"}
    assert s3_storage_options(conn) == {}


def test_the_app_reads_job_results_from_the_connections_endpoint():
    assert s3_storage_options(OWN) == {
        "key": "k", "secret": "s", "client_kwargs": {"endpoint_url": ENDPOINT, "region_name": "eu-west-1"}}


def test_botocore_in_the_job_resolves_the_endpoint_from_that_env(monkeypatch):
    import boto3

    for name, value in cloud_secret_env("s3", OWN).items():
        monkeypatch.setenv(name, value)
    assert boto3.session.Session().client("s3").meta.endpoint_url == ENDPOINT


@pytest.mark.parametrize("conn,custom", [(OWN, True), (AWS, False)])
def test_the_portfolio_sample_goes_to_the_connections_store(monkeypatch, conn, custom):
    from app.api import server

    async def get_conn(_id):
        return dict(conn)

    opened = []

    async def open_store(uri, c):
        opened.append((uri, c.get("endpoint_url")))
        return "store", ""

    monkeypatch.setattr(server, "get_cloud_connection", get_conn)
    monkeypatch.setattr(server, "_store_from_connection_uri", open_store)
    sess = {"data_source_location": "s3://b/dir/x.csv", "connection_id": "c1"}
    assert asyncio.run(server._custom_endpoint_store(sess)) == ("store" if custom else None)
    assert opened == ([("s3://b", ENDPOINT)] if custom else [])


def test_direct_mode_sampling_sends_a_custom_endpoint_with_its_keys(monkeypatch):
    from app.agents.sampling_async import _direct_endpoint_env

    monkeypatch.setenv("RAY_DASHBOARD_URL", "http://ray:8265")
    assert _direct_endpoint_env("s3", OWN) == {"secret_env": cloud_secret_env("s3", OWN)}
    assert _direct_endpoint_env("s3", AWS) == {}, "AWS keeps the cluster's own identity, as before"
    monkeypatch.delenv("RAY_DASHBOARD_URL")
    assert _direct_endpoint_env("s3", OWN) == {}, "KubeRay mode already has the job's Secret"
