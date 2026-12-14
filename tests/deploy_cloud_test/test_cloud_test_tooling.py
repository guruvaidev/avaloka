"""Offline checks on the EKS/AKS live-test tooling in deploy/cloud-test.

Nothing here talks to a cloud. The Terraform is read as text (and, when providers
are initialised locally, checked against their schemas); run.sh is run with stub
tools on PATH so the teardown and sweep logic can be exercised for real.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CT = ROOT / "deploy" / "cloud-test"
RUN_SH = CT / "run.sh"

# Every resource type used, with whether the provider gives it a tags attribute.
# A new resource type fails test_every_resource_type_is_classified until it is
# added here, which is the point: someone must decide whether it can be tagged.
TAGGABLE = {
    "eks": {
        "aws_vpc", "aws_internet_gateway", "aws_subnet", "aws_route_table", "aws_iam_role",
        "aws_eks_cluster", "aws_eks_node_group", "aws_iam_openid_connect_provider",
        "aws_eks_addon", "aws_s3_bucket", "aws_budgets_budget",
    },
    "aks": {
        "azurerm_resource_group", "azurerm_virtual_network", "azurerm_network_security_group",
        "azurerm_kubernetes_cluster", "azurerm_kubernetes_cluster_node_pool",
        "azurerm_storage_account", "azurerm_user_assigned_identity",
    },
}
NOT_TAGGABLE = {
    "eks": {
        "aws_route_table_association", "aws_iam_role_policy_attachment", "aws_iam_role_policy",
        "aws_s3_bucket_public_access_block", "aws_s3_bucket_lifecycle_configuration",
    },
    "aks": {
        "azurerm_subnet", "azurerm_subnet_network_security_group_association",
        "azurerm_storage_container", "azurerm_federated_identity_credential",
        "azurerm_role_assignment", "azurerm_consumption_budget_resource_group",
    },
}
CLOUDS = ["eks", "aks"]

pytestmark = pytest.mark.skipif(not shutil.which("jq"), reason="run.sh needs jq")


def _strip_comments(text: str) -> str:
    return "\n".join(re.sub(r"(^|\s)#.*$", "", ln) for ln in text.splitlines())


def _tf_text(cloud: str) -> str:
    return _strip_comments("\n".join(p.read_text() for p in sorted((CT / cloud).glob("*.tf"))))


def _blocks(text: str, kind: str = "resource"):
    """Yield (type, name, body) for each top-level `resource "t" "n" { ... }`."""
    for m in re.finditer(rf'^{kind}\s+"([^"]+)"\s+"([^"]+)"\s*\{{', text, re.M):
        depth, i = 1, m.end()
        while depth and i < len(text):
            depth += {"{": 1, "}": -1}.get(text[i], 0)
            i += 1
        yield m.group(1), m.group(2), text[m.end():i - 1]


@pytest.mark.parametrize("cloud", CLOUDS)
def test_every_resource_type_is_classified(cloud):
    used = {t for t, _, _ in _blocks(_tf_text(cloud))}
    unknown = used - TAGGABLE[cloud] - NOT_TAGGABLE[cloud]
    assert not unknown, f"classify these resource types as taggable or not: {sorted(unknown)}"


@pytest.mark.parametrize("cloud", CLOUDS)
def test_every_taggable_resource_carries_the_run_tag(cloud):
    missing = []
    for rtype, name, body in _blocks(_tf_text(cloud)):
        if rtype not in TAGGABLE[cloud]:
            continue
        if not re.search(r"^\s*tags\s*=\s*(local\.tags|merge\(\s*local\.tags)", body, re.M):
            missing.append(f"{rtype}.{name}")
    assert not missing, f"no run tag on: {missing}"


def test_aks_default_node_pool_is_tagged():
    body = next(b for t, _, b in _blocks(_tf_text("aks")) if t == "azurerm_kubernetes_cluster")
    pool = body[body.index("default_node_pool"):]
    assert re.search(r"tags\s*=\s*local\.tags", pool[: pool.index("identity")])


@pytest.mark.parametrize("cloud", CLOUDS)
def test_tag_set_has_run_id_and_expiry(cloud):
    text = _tf_text(cloud)
    locals_body = next(b for t, _, b in _blocks(text.replace("locals", 'resource "l" "l"'), "resource") if t == "l")
    assert '"avaloka-test"' in locals_body and "var.run_id" in locals_body
    assert '"avaloka-expires"' in locals_body and "var.expires_at" in locals_body


def test_aws_provider_sets_default_tags_as_a_backstop():
    assert re.search(r"default_tags\s*\{\s*tags\s*=\s*local\.tags", _tf_text("eks"))


@pytest.mark.parametrize("cloud", CLOUDS)
def test_nothing_is_open_to_the_world(cloud):
    text = _tf_text(cloud)
    # The only 0.0.0.0/0 allowed is the VPC's default route to its internet gateway.
    for rtype, name, body in _blocks(text):
        if "0.0.0.0/0" in body:
            assert rtype == "aws_route_table" and "gateway_id" in body, f"{rtype}.{name} opens 0.0.0.0/0"
    assert "remote_access" not in text, "no SSH key / SSH ingress is ever configured"
    assert not re.search(r"^\s*resource\s+\"aws_(security_group|vpc_security_group_ingress_rule)", text, re.M)
    assert not re.search(r"^\s*resource\s+\"azurerm_network_security_rule", text, re.M)


@pytest.mark.parametrize("cloud", CLOUDS)
def test_api_endpoint_is_restricted_to_the_caller(cloud):
    text = _tf_text(cloud)
    key = "public_access_cidrs" if cloud == "eks" else "authorized_ip_ranges"
    assert re.search(rf"{key}\s*=\s*\[var\.caller_cidr\]", text)
    assert "endswith(var.caller_cidr, \"/32\")" in text


def test_eks_private_endpoint_stays_on_or_nodes_cannot_join():
    assert re.search(r"endpoint_private_access\s*=\s*true", _tf_text("eks"))


def test_eks_has_the_addons_the_chart_needs():
    text = _tf_text("eks")
    assert 'addon_name               = "aws-ebs-csi-driver"' in text.replace("  ", " ") or "aws-ebs-csi-driver" in text
    assert "extraVolumeTags" in text, "PVC volumes must carry the run tag"
    assert "enableNetworkPolicy" in text


@pytest.mark.parametrize("cloud", CLOUDS)
def test_budget_alarm_exists_and_has_a_recipient(cloud):
    text = _tf_text(cloud)
    kind = "aws_budgets_budget" if cloud == "eks" else "azurerm_consumption_budget_resource_group"
    assert any(t == kind for t, _, _ in _blocks(text))
    assert "var.alert_email" in text and "var.max_usd" in text


def _var_body(cloud, name):
    text = _strip_comments((CT / cloud / "variables.tf").read_text())
    return next(b for t, n, b in _blocks(text.replace("variable", 'resource "variable"'), "resource") if n == name)


def test_aks_location_has_no_default_so_the_caller_must_choose():
    assert not re.search(r"^\s*default\s*=", _var_body("aks", "location"), re.M)


def test_eks_region_defaults_to_ohio_and_is_a_variable():
    assert re.search(r'default\s*=\s*"us-east-2"', _var_body("eks", "region"))
    assert "var.region" in _tf_text("eks")


def test_eks_workers_share_one_az_and_there_is_no_nat():
    text = _tf_text("eks")
    assert "aws_nat_gateway" not in text and "aws_eip" not in text
    body = next(b for t, _, b in _blocks(text) if t == "aws_eks_node_group")
    assert re.search(r"subnet_ids\s*=\s*\[aws_subnet\.public\[0\]\.id\]", body)
    assert len(re.findall(r"aws_subnet\.public\[\*\]", text)) >= 1, "the control plane keeps two subnets"


def test_eks_bucket_expires_test_data():
    assert re.search(r"expiration\s*\{\s*days\s*=\s*1", _tf_text("eks"))


def test_no_secrets_or_account_ids_in_the_tree():
    pattern = re.compile(r"AKIA[0-9A-Z]{16}|aws_secret_access_key|-----BEGIN [A-Z ]*PRIVATE KEY|\b\d{12}\b(?=.*arn:aws)")
    for p in CT.rglob("*"):
        if p.is_file() and ".terraform" not in p.parts and p.suffix in {".tf", ".sh", ".yaml", ".hcl"}:
            assert not pattern.search(p.read_text()), p


def test_state_and_tfvars_are_gitignored():
    ignore = (CT / ".gitignore").read_text()
    for needle in (".terraform/", "*.tfstate", "*.tfvars"):
        assert needle in ignore
    assert ".terraform.lock.hcl" not in ignore, "the provider lock files should be committed"


def _schema_tags(cloud):
    tf = os.environ.get("TERRAFORM", "terraform").split()
    if not shutil.which(tf[-1]) or not (CT / cloud / ".terraform" / "providers").exists():
        pytest.skip("terraform providers not initialised here")
    out = subprocess.run([*tf, f"-chdir={CT / cloud}", "providers", "schema", "-json"],
                         capture_output=True, text=True, timeout=120)
    if out.returncode:
        pytest.skip("terraform could not read the provider schema")
    schemas = json.loads(out.stdout)["provider_schemas"]
    return {t: ("tags" in (s["block"].get("attributes") or {})) for p in schemas.values()
            for t, s in p.get("resource_schemas", {}).items()}


@pytest.mark.parametrize("cloud", CLOUDS)
def test_classification_matches_the_provider_schema(cloud):
    """The hand-kept lists above must agree with what the providers actually support."""
    supports = _schema_tags(cloud)
    used = {t for t, _, _ in _blocks(_tf_text(cloud))}
    wrong_yes = [t for t in used & TAGGABLE[cloud] if not supports.get(t)]
    wrong_no = [t for t in used & NOT_TAGGABLE[cloud] if supports.get(t)]
    assert not wrong_yes, f"listed taggable but the provider has no tags: {wrong_yes}"
    assert not wrong_no, f"listed untaggable but the provider has tags: {wrong_no}"


# --------------------------------------------------------------------------- run.sh
def _sh(*args, env=None, timeout=60):
    e = {**os.environ, "AVALOKA_CLOUD_TEST_HOME": str(Path(os.environ.get("TMPDIR", "/tmp")) / "avt-test-state")}
    e.update(env or {})
    return subprocess.run(["bash", str(RUN_SH), *args], capture_output=True, text=True, env=e, timeout=timeout)


BASE = ["--cloud", "eks", "--region", "us-east-2", "--alert-email", "t@example.invalid"]


def test_refuses_without_max_hours():
    r = _sh("up", *BASE, "--max-usd", "5", "--dry-run")
    assert r.returncode == 2 and "--max-hours" in r.stderr


def test_refuses_without_max_usd():
    r = _sh("up", *BASE, "--max-hours", "2", "--dry-run")
    assert r.returncode == 2 and "--max-usd" in r.stderr


def test_refuses_caps_above_the_ceilings():
    assert _sh("up", *BASE, "--max-hours", "9", "--max-usd", "5", "--dry-run").returncode == 2
    assert _sh("up", *BASE, "--max-hours", "2", "--max-usd", "21", "--dry-run").returncode == 2


def test_refuses_when_the_worst_case_exceeds_the_usd_cap():
    r = _sh("up", *BASE, "--max-hours", "8", "--max-usd", "2", "--dry-run")
    assert r.returncode == 2 and "exceeds --max-usd" in r.stderr


def test_estimate_prints_the_hourly_cost_first():
    r = _sh("estimate", "--cloud", "aks", "--max-hours", "2", "--max-usd", "5")
    assert r.returncode == 0 and "/hour" in r.stderr and "no resources were created" in r.stderr


def test_aks_location_is_required():
    r = _sh("up", "--cloud", "aks", "--alert-email", "t@example.invalid", "--max-hours", "2", "--max-usd", "5", "--dry-run")
    assert r.returncode == 2 and "--location" in r.stderr


@pytest.mark.parametrize("cloud,extra", [("eks", ["--region", "us-east-2"]), ("aks", ["--location", "eastus"])])
def test_dry_run_prints_every_stage_and_runs_none(cloud, extra, tmp_path):
    r = _sh("all", "--cloud", cloud, *extra, "--alert-email", "t@example.invalid",
            "--max-hours", "3", "--max-usd", "5", "--dry-run",
            env={"AVALOKA_CLOUD_TEST_HOME": str(tmp_path)})
    assert r.returncode == 0, r.stderr
    out = r.stderr
    for needle in ("terraform", "init", "apply", "helm upgrade --install avaloka", "values-" + cloud + ".yaml",
                   "destroy", "SWEEP", "avaloka-test="):
        assert needle in out, needle
    assert "/health" in out and "raycluster" in out.lower()
    assert list(tmp_path.iterdir()) == [], "a dry run must not create state"
    assert out.index("apply") < out.index("destroy") < out.index("SWEEP")


def test_dry_run_never_prints_a_secret(tmp_path):
    secrets = tmp_path / "s.env"
    secrets.write_text("OPENROUTER_API_KEY=sk-should-never-appear\n")
    secrets.chmod(0o600)
    r = _sh("all", *BASE, "--max-hours", "2", "--max-usd", "5", "--dry-run",
            env={"AVALOKA_SECRETS_FILE": str(secrets), "AVALOKA_CLOUD_TEST_HOME": str(tmp_path / "st")})
    assert "sk-should-never-appear" not in r.stdout + r.stderr


def test_sweep_checks_run_by_tag_not_by_name_pattern():
    text = _strip_comments((CT / "lib" / "sweep.sh").read_text())
    assert "delete-" not in text and " delete " not in text and "terminate-" not in text, "the sweep must be read-only"
    assert "avaloka-test" in text


# A stub toolbox lets the real teardown code run against a pretend cloud.
STUB = textwrap.dedent(
    r"""#!/usr/bin/env bash
    n="$(basename "$0")"
    echo "$n $*" >>"$STUB_LOG"
    case "$n" in
      terraform)
        for a in "$@"; do case "$a" in -state=*) st="${a#-state=}";; esac; done
        case " $* " in
          *" apply "*) [ "${STUB_FAIL_APPLY:-0}" = 1 ] && { echo "apply exploded" >&2; exit 1; }
                       [ -n "${st:-}" ] && echo '{}' >"$st" ;;
          *" destroy "*) [ -n "${st:-}" ] && echo '{}' >"$st" ;;
          *" output "*) echo "stub-${@: -1}" ;;
        esac ;;
      aws)
        case "$*" in
          *"sts get-caller-identity"*) echo 123456789012 ;;
          *"describe-cluster"*|*"get-role"*|*"head-bucket"*|*"describe-budget"*)
            echo "An error occurred (NotFound) when calling the operation" >&2; exit 254 ;;
          *"describe-volumes"*"tag:avaloka-test"*) [ "${STUB_LEFTOVER:-0}" = 1 ] && echo '["vol-0leftover"]' || echo '[]' ;;
          *"describe-vpcs"*"--query"*"Vpcs[0].VpcId"*) echo None ;;
          *) echo '[]' ;;
        esac ;;
      curl) echo 203.0.113.9 ;;
    esac
    exit 0
    """
)


@pytest.fixture
def toolbox(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("terraform", "aws", "curl", "kubectl", "helm"):
        (bin_dir / name).write_text(STUB)
        (bin_dir / name).chmod(0o755)
    log = tmp_path / "calls.log"
    log.touch()
    env = {"PATH": f"{bin_dir}:{os.environ['PATH']}", "STUB_LOG": str(log), "TERRAFORM": str(bin_dir / "terraform"),
           "AVALOKA_CLOUD_TEST_HOME": str(tmp_path / "state"), "AVALOKA_SECRETS_FILE": str(tmp_path / "none.env")}
    return env, log


def test_failed_apply_still_destroys_and_sweeps(toolbox):
    env, log = toolbox
    r = _sh("up", *BASE, "--max-hours", "2", "--max-usd", "5", "--yes", env={**env, "STUB_FAIL_APPLY": "1"})
    calls = log.read_text()
    assert r.returncode != 0
    assert "apply" in calls and "destroy" in calls, "a failed apply must still destroy what exists"
    assert calls.index("apply") < calls.index("destroy")
    assert "resourcegroupstaggingapi get-resources" in calls, "the sweep must run after the destroy"
    assert "TEARDOWN VERIFIED" in r.stderr


def test_sweep_fails_loudly_when_a_tagged_resource_remains(toolbox):
    env, log = toolbox
    r = _sh("up", *BASE, "--max-hours", "2", "--max-usd", "5", "--yes",
            env={**env, "STUB_FAIL_APPLY": "1", "STUB_LEFTOVER": "1"})
    assert r.returncode == 3, r.stderr
    assert "LEFTOVER" in r.stderr and "vol-0leftover" in r.stderr
    assert "TEARDOWN INCOMPLETE" in r.stderr and "BILLING" in r.stderr


def test_down_is_idempotent_and_sweeps_without_state(toolbox):
    env, log = toolbox
    r = _sh("down", "--run-id", "avt-000000-abcd", "--cloud", "eks", "--region", "us-east-2", env=env)
    assert r.returncode == 0, r.stderr
    assert "no apply was ever attempted" in r.stderr and "TEARDOWN VERIFIED" in r.stderr
    assert "destroy" not in log.read_text(), "nothing to destroy, so terraform must not be asked to"


def test_sweep_cannot_pass_when_the_cloud_cannot_be_asked(toolbox):
    env, _ = toolbox
    (Path(env["PATH"].split(":")[0]) / "aws").write_text("#!/usr/bin/env bash\ncase \"$*\" in *sts*) echo 1;; *) echo 'AccessDenied: no' >&2; exit 255;; esac\n")
    r = _sh("down", "--run-id", "avt-000000-abcd", "--cloud", "eks", "--region", "us-east-2",
            env={**env, "PATH": env["PATH"]})
    assert r.returncode != 0, "an unreadable cloud must count as dirty, not clean"


def test_eks_region_defaults_in_run_sh_and_estimate_shows_spot_and_fixed_control_plane():
    r = _sh("up", "--cloud", "eks", "--alert-email", "t@example.invalid", "--max-hours", "2", "--max-usd", "5", "--dry-run")
    assert r.returncode == 0 and "--region us-east-2" in r.stderr
    e = _sh("estimate", "--cloud", "eks", "--max-hours", "2", "--max-usd", "5")
    assert "Spot" in e.stderr and "0.10" in e.stderr and "not read from a price page" in e.stderr


def test_xlarge_nodes_raise_the_estimate():
    small = _sh("estimate", "--cloud", "eks", "--max-hours", "2", "--max-usd", "5").stderr
    big = _sh("estimate", "--cloud", "eks", "--max-hours", "2", "--max-usd", "5", "--nodes", "xlarge").stderr
    assert "$0.30/hour" in small and "$0.48/hour" in big


def test_aws_policy_is_valid_and_scoped():
    policy = json.loads((CT / "iam" / "aws-test-principal-policy.json").read_text())
    for st in policy["Statement"]:
        acts = st["Action"] if isinstance(st["Action"], list) else [st["Action"]]
        assert "*" not in acts and not any(a in ("iam:*", "ec2:*", "eks:*") for a in acts), st["Sid"]
        if any(a.startswith(("iam:Create", "iam:Delete", "iam:Attach", "iam:Put")) for a in acts):
            assert "avt-" in json.dumps(st.get("Resource")) or "oidc-provider" in json.dumps(st.get("Resource")) \
                or st["Sid"] == "ServiceLinkedRolesEksNeeds", st["Sid"]


def test_iam_check_is_read_only_and_dry_runs():
    text = _strip_comments((CT / "lib" / "iamcheck.sh").read_text())
    for verb in (" create-role", " delete-", " put-", " attach-", "terminate-", " run-instances"):
        assert verb not in text, verb
    r = _sh("iam-check", "--cloud", "eks", "--dry-run")
    assert r.returncode == 0 and "simulate-principal-policy" in r.stderr


def test_iam_check_reports_a_missing_permission(toolbox):
    env, _ = toolbox
    bin_dir = Path(env["PATH"].split(":")[0])
    (bin_dir / "aws").write_text(
        "#!/usr/bin/env bash\n"
        'case "$*" in *get-caller-identity*Arn*) echo arn:aws:iam::123456789012:user/tester;;\n'
        "*get-caller-identity*) echo 123456789012;;\n"
        "*simulate-principal-policy*) echo 'eks:CreateCluster';;\n"
        "*) echo '[]';; esac\n")
    r = _sh("iam-check", "--cloud", "eks", env=env)
    assert r.returncode == 1 and "MISSING" in r.stderr and "eks:CreateCluster" in r.stderr
