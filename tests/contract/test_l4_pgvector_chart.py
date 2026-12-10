"""The chart's opt-in pgvector Postgres for Layer 4 (memory.l4Backend=pgvector).

The main Postgres stays postgres:16-alpine: it has no pgvector, and a data
directory it wrote must not be started under the Debian pgvector image
(docs/upgrade-l4-pgvector.md, measured). So Layer 4 gets its OWN small Postgres,
rendered only when the operator selects the backend. Pinned here:

  * default values render exactly the objects they rendered before this change:
    nothing named pgvector, no pgvector image, no MEMORY_L4_PGVECTOR_URL;
  * memory.l4Backend=pgvector adds one StatefulSet and two Services, the image
    is pinned by digest, the app is pointed at it, the main postgres is untouched;
  * memory.pgvector.externalUrl renders no database and puts the URL (it has a
    password) in the Secret; with existingSecret that is a render error;
  * an install upgraded with --reuse-values still renders by default, and says
    what to do when it selects the backend without the new block.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from tests.contract.test_chart_reuse_values import CHART, OLD_VALUES as _OLD_VALUES_FILE, _helm

FIXTURES = _OLD_VALUES_FILE.parent  # 1.6.2 has the one stored-values fixture (the 1.6 kind release)
OLD_VALUES = [_OLD_VALUES_FILE.name]


def _render(tmp_path: Path, *args: str, old_values: str = ""):
    chart = tmp_path / "avaloka"
    shutil.copytree(CHART, chart)
    if old_values:
        shutil.copyfile(FIXTURES / old_values, chart / "values.yaml")
    run = subprocess.run([_helm(), "template", "avaloka", str(chart), *args],
                         capture_output=True, text=True, timeout=180)
    docs = [d for d in yaml.safe_load_all(run.stdout) if isinstance(d, dict)] if run.returncode == 0 else []
    return run.returncode, docs, run.stderr


def _objects(docs):
    return sorted((d["kind"], d["metadata"]["name"]) for d in docs)


def _config(docs) -> dict:
    return next(d for d in docs if d["kind"] == "ConfigMap" and d["metadata"]["name"] == "avaloka-config").get("data") or {}


def _secret(docs) -> dict:
    return next(d for d in docs if d["kind"] == "Secret" and d["metadata"]["name"] == "avaloka-secrets").get("stringData") or {}


def _by(docs, kind, name):
    return next(d for d in docs if d["kind"] == kind and d["metadata"]["name"] == name)


ON = ("--set", "memory.l4Backend=pgvector")


def test_default_render_has_nothing_pgvector(tmp_path):
    code, docs, err = _render(tmp_path)
    assert code == 0, err[-800:]
    assert [o for o in _objects(docs) if "pgvector" in o[1]] == []
    assert _config(docs)["MEMORY_L4_BACKEND"] == "none"
    assert "MEMORY_L4_PGVECTOR_URL" not in _config(docs) and "MEMORY_L4_PGVECTOR_URL" not in _secret(docs)
    assert "pgvector/pgvector" not in yaml.safe_dump(docs)


def test_the_pgvector_values_alone_add_no_object(tmp_path):
    base = _render(tmp_path / "a")[1]
    code, docs, err = _render(tmp_path / "b", "--set", "memory.pgvector.deploy=true",
                              "--set", "memory.pgvector.persistence.size=50Gi")
    assert code == 0, err[-800:]
    assert _objects(docs) == _objects(base)


def test_selecting_the_backend_adds_one_statefulset_and_two_services(tmp_path):
    base = _render(tmp_path / "a")[1]
    code, docs, err = _render(tmp_path / "b", *ON)
    assert code == 0, err[-800:]
    assert sorted(set(_objects(docs)) - set(_objects(base))) == [
        ("Service", "avaloka-pgvector"), ("Service", "avaloka-pgvector-hl"), ("StatefulSet", "avaloka-pgvector")]
    assert set(_objects(base)) - set(_objects(docs)) == set()
    sts = _by(docs, "StatefulSet", "avaloka-pgvector")
    c = sts["spec"]["template"]["spec"]["containers"][0]
    assert c["image"].startswith("pgvector/pgvector:pg16@sha256:") and len(c["image"].split("sha256:")[1]) == 64
    assert c["resources"]["requests"] and c["resources"]["limits"] and c["readinessProbe"]
    assert sts["spec"]["replicas"] == 1 and sts["spec"]["volumeClaimTemplates"]
    assert _config(docs)["MEMORY_L4_BACKEND"] == "pgvector"
    url = _config(docs)["MEMORY_L4_PGVECTOR_URL"]
    assert url.startswith("postgresql://avaloka:") and url.endswith("@avaloka-pgvector:5432/avaloka_l4")


def test_the_main_postgres_is_untouched(tmp_path):
    for args in ((), ON):
        code, docs, err = _render(tmp_path / ("x" + str(len(args))), *args)
        assert code == 0, err[-800:]
        main = _by(docs, "StatefulSet", "avaloka-postgres")["spec"]["template"]["spec"]["containers"][0]
        assert main["image"] == "postgres:16-alpine"
        assert _config(docs)["POSTGRES_URL"].endswith("@avaloka-postgres:5432/avaloka")


def test_an_external_url_renders_no_database_and_lives_in_the_secret(tmp_path):
    code, docs, err = _render(tmp_path, *ON, "--set", "memory.pgvector.externalUrl=postgresql://u:pw@db.example/l4")
    assert code == 0, err[-800:]
    assert [o for o in _objects(docs) if "pgvector" in o[1]] == []
    assert _secret(docs)["MEMORY_L4_PGVECTOR_URL"] == "postgresql://u:pw@db.example/l4"
    assert "MEMORY_L4_PGVECTOR_URL" not in _config(docs)


def test_deploy_false_without_a_url_falls_back_to_postgres_url(tmp_path):
    code, docs, err = _render(tmp_path, *ON, "--set", "memory.pgvector.deploy=false")
    assert code == 0, err[-800:]
    assert [o for o in _objects(docs) if "pgvector" in o[1]] == []
    assert "MEMORY_L4_PGVECTOR_URL" not in _config(docs) and _config(docs)["MEMORY_L4_BACKEND"] == "pgvector"


def test_an_external_url_with_existing_secret_is_refused(tmp_path):
    code, _, err = _render(tmp_path, *ON, "--set", "memory.pgvector.externalUrl=postgresql://u:pw@h/d",
                           "--set", "existingSecret=mine")
    assert code != 0 and "MEMORY_L4_PGVECTOR_URL" in err


@pytest.mark.parametrize("fixture", OLD_VALUES)
def test_reuse_values_installs_render_by_default_and_are_told_what_to_do_when_they_opt_in(tmp_path, fixture):
    code, docs, err = _render(tmp_path / "a", old_values=fixture)
    assert code == 0, err[-800:]
    assert [o for o in _objects(docs) if "pgvector" in o[1]] == []
    code, _, err = _render(tmp_path / "b", *ON, old_values=fixture)
    assert code != 0 and "reset-then-reuse-values" in err
    code, _, err = _render(tmp_path / "c", *ON, "--set", "memory.pgvector.deploy=true", old_values=fixture)
    assert code != 0 and "reset-then-reuse-values" in err  # a partial block is not enough
    code, docs, err = _render(tmp_path / "d", *ON, "--set", "memory.pgvector.externalUrl=postgresql://u:p@h/d",
                              old_values=fixture)
    assert code == 0, err[-800:]  # an external database needs nothing from the new block
