#!/usr/bin/env bash
# Repeatable, cost-capped, reversible live test of Avaloka on EKS or AKS.
#
#   run.sh estimate --cloud eks|aks --max-hours H --max-usd U
#   run.sh all      --cloud eks|aks --max-hours H --max-usd U ...   up + test + verified teardown
#   run.sh up       ...   create the cluster and install Avaloka (tears down if it fails)
#   run.sh test     --run-id ID   smoke test, then verified teardown (unless --keep)
#   run.sh down     --run-id ID   verified teardown only
#   run.sh status   [--run-id ID --cloud C]   what is running, cost so far, leaked runs
#   run.sh iam-check --cloud C   read-only: which permissions the logged-in principal lacks
#
# Every command that touches a cloud, a cluster or the disk goes through run(), so
# --dry-run prints the full sequence without executing any of it.
#
# Teardown acts only on resources carrying this run's avaloka-test=<run-id> tag:
# `terraform destroy` of the stack this run created, then an independent sweep by tag
# that FAILS LOUDLY (exit 3) if anything with the tag is still there. Nothing is ever
# deleted by name pattern, and nothing untagged is touched.
#
# Credentials are never read from, or written to, this repository. Cloud logins are
# yours (`aws sso login`, `az login`). An optional model-provider key comes from
# ~/.config/avaloka/secrets.env (or the file AVALOKA_SECRETS_FILE names) and reaches the cluster through a mode-600 values file,
# never the command line.

set -Eeuo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$HERE/../.." && pwd)"
CHART="$REPO_ROOT/deploy/helm/avaloka"

# --- cost model --------------------------------------------------------------
# UPPER BOUNDS in USD per hour from on-demand list prices (us-east-1 / eastus),
# covering compute, disks, public IPv4 and load-balancer hours. Spot makes the real
# figure lower. They are estimates to check against the provider's price page, not
# quotes; --max-usd, the watchdog and the budget alarm are what bound the spend.
# EKS, 2 x 2 vCPU/8 GiB nodes: control plane 0.10 (fixed) + 2 x 0.083 on-demand + about
# 0.025 for EBS and public IPv4 = 0.29, rounded up. With Spot nodes the expectation is
# about 0.19. Two 4 vCPU/16 GiB nodes (--nodes xlarge) are about 0.48 / 0.26.
# All remembered list prices (us-east-2 equals us-east-1), NOT read from a price page.
EST_EKS_PER_HOUR="${AVALOKA_CLOUD_TEST_EKS_PER_HOUR:-0.30}"
EST_EKS_SPOT_PER_HOUR="0.19"
EST_EKS_XL_PER_HOUR="0.48"
EST_EKS_XL_SPOT_PER_HOUR="0.26"
EST_AKS_PER_HOUR="${AVALOKA_CLOUD_TEST_AKS_PER_HOUR:-0.45}"
# Ceilings a caller cannot talk past by typing a bigger number.
HOURS_CEILING="${AVALOKA_CLOUD_TEST_HOURS_CEILING:-8}"
USD_CEILING="${AVALOKA_CLOUD_TEST_USD_CEILING:-20}"

STATE_ROOT="${AVALOKA_CLOUD_TEST_HOME:-${XDG_STATE_HOME:-$HOME/.local/state}/avaloka/cloud-test-runs}"
SECRETS_FILE="${AVALOKA_SECRETS_FILE:-$HOME/.config/avaloka/secrets.env}"
read -r -a TF <<<"${TERRAFORM:-terraform}"
export CHECKPOINT_DISABLE=1

NODES="large"
CMD="" CLOUD="" MAX_HOURS="" MAX_USD="" REGION="" SUBSCRIPTION=""
ALERT_EMAIL="${AVALOKA_CLOUD_TEST_ALERT_EMAIL:-}"
RUN_ID="" DRY_RUN=0 ASSUME_YES=0 KEEP=0 K8S_VERSION="" CAPACITY="SPOT" IMAGE_TAG="main"
NS="avaloka"
TEARDOWN_ON_EXIT=0
WATCHDOG_PID=""
RUN_DIR=""
EXPIRES=""
STARTED=0

die() { printf 'run.sh: %s\n' "$*" >&2; exit 2; }
say() { printf '%s\n' "$*" >&2; }
loud() {
  printf '\n################################################################\n' >&2
  local l
  for l in "$@"; do printf '# %s\n' "$l" >&2; done
  printf '################################################################\n\n' >&2
}

# run: print the command, then execute it unless --dry-run.
run() {
  printf '+' >&2; printf ' %q' "$@" >&2; printf '\n' >&2
  if [ "$DRY_RUN" = 1 ]; then return 0; fi
  "$@"
}

# capture VAR PLACEHOLDER cmd...: run a read-only probe and store its stdout in VAR.
capture() {
  local __var="$1" __ph="$2"
  shift 2
  printf '+' >&2; printf ' %q' "$@" >&2; printf '\n' >&2
  if [ "$DRY_RUN" = 1 ]; then printf -v "$__var" '%s' "$__ph"; return 0; fi
  local __out
  __out="$("$@")"
  printf -v "$__var" '%s' "$__out"
}

usage() { sed -n '2,20p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit "${1:-2}"; }

# --- arguments -----------------------------------------------------------------
[ $# -ge 1 ] || usage
CMD="$1"
shift
case "$CMD" in
  estimate | all | up | test | down | status | iam-check) ;;
  -h | --help | help) usage 0 ;;
  *) die "unknown command '$CMD' (estimate|all|up|test|down|status|iam-check)" ;;
esac
while [ $# -gt 0 ]; do
  case "$1" in
    --cloud) CLOUD="${2:-}"; shift 2 ;;
    --max-hours) MAX_HOURS="${2:-}"; shift 2 ;;
    --max-usd) MAX_USD="${2:-}"; shift 2 ;;
    --region | --location) REGION="${2:-}"; shift 2 ;;
    --subscription) SUBSCRIPTION="${2:-}"; shift 2 ;;
    --alert-email) ALERT_EMAIL="${2:-}"; shift 2 ;;
    --run-id) RUN_ID="${2:-}"; shift 2 ;;
    --k8s-version) K8S_VERSION="${2:-}"; shift 2 ;;
    --nodes) NODES="${2:-}"; shift 2 ;;
    --on-demand) CAPACITY="ON_DEMAND"; shift ;;
    --image-tag) IMAGE_TAG="${2:-}"; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    --yes) ASSUME_YES=1; shift ;;
    --keep) KEEP=1; shift ;;
    -h | --help) usage 0 ;;
    *) die "unknown option '$1'" ;;
  esac
done

is_num() { awk -v v="$1" 'BEGIN{exit !(v ~ /^[0-9]+(\.[0-9]+)?$/ && v+0 > 0)}'; }
gt() { awk -v a="$1" -v b="$2" 'BEGIN{exit !(a+0 > b+0)}'; }
mul() { awk -v a="$1" -v b="$2" 'BEGIN{printf "%.2f", a*b}'; }

# --- run state ----------------------------------------------------------------
load_run() {
  [ -n "$RUN_ID" ] || die "--run-id is required for '$CMD'"
  [[ "$RUN_ID" =~ ^avt-[a-z0-9-]{4,24}$ ]] || die "run id '$RUN_ID' does not look like avt-<...>"
  RUN_DIR="$STATE_ROOT/$RUN_ID"
  if [ ! -f "$RUN_DIR/run.env" ]; then
    if [ "$DRY_RUN" = 1 ]; then
      [ -n "$CLOUD" ] || die "--cloud is required with --dry-run when there is no state for $RUN_ID"
      return 0
    fi
    if [ "$CMD" = down ] && [ -n "$CLOUD" ] && [ -n "$REGION" ]; then
      say "no local state for $RUN_ID: sweeping by tag only (no VPC or OIDC ids to check)"
      return 0
    fi
    die "no state for $RUN_ID under $STATE_ROOT (for 'down' without state pass --cloud and --region/--location)"
  fi
  # shellcheck disable=SC1091
  . "$RUN_DIR/run.env"
}

save_env() { # key value
  if [ "$DRY_RUN" = 1 ]; then say "+ record $1 in run.env"; return 0; fi
  printf '%s=%q\n' "$1" "$2" >>"$RUN_DIR/run.env"
}

module_dir() { printf '%s/%s' "$HERE" "$CLOUD"; }

tf() {
  run env TF_DATA_DIR="$RUN_DIR/.terraform" "${TF[@]}" -chdir="$(module_dir)" "$@"
}

tf_out() { # name -> value
  if [ "$DRY_RUN" = 1 ]; then printf '<%s>' "$1"; return 0; fi
  TF_DATA_DIR="$RUN_DIR/.terraform" "${TF[@]}" -chdir="$(module_dir)" output -state="$RUN_DIR/terraform.tfstate" -raw "$1"
}

# --- estimate -----------------------------------------------------------------
hourly() {
  case "$CLOUD" in
    eks) if [ "$NODES" = xlarge ]; then printf '%s' "$EST_EKS_XL_PER_HOUR"; else printf '%s' "$EST_EKS_PER_HOUR"; fi ;;
    aks) printf '%s' "$EST_AKS_PER_HOUR" ;;
  esac
}

check_caps() {
  [ -n "$CLOUD" ] || die "--cloud eks|aks is required"
  case "$CLOUD" in eks | aks) ;; *) die "--cloud must be eks or aks" ;; esac
  case "$NODES" in large | xlarge) ;; *) die "--nodes must be large or xlarge" ;; esac
  [ -n "$MAX_HOURS" ] || die "refusing to run without --max-hours"
  [ -n "$MAX_USD" ] || die "refusing to run without --max-usd"
  is_num "$MAX_HOURS" || die "--max-hours must be a positive number"
  is_num "$MAX_USD" || die "--max-usd must be a positive number"
  if gt "$MAX_HOURS" "$HOURS_CEILING"; then die "--max-hours $MAX_HOURS exceeds the ceiling of $HOURS_CEILING"; fi
  if gt "$MAX_USD" "$USD_CEILING"; then die "--max-usd $MAX_USD exceeds the ceiling of $USD_CEILING"; fi
  local rate est
  rate="$(hourly)"
  est="$(mul "$rate" "$MAX_HOURS")"
  say "Estimated cost ($CLOUD): up to \$$rate/hour (on-demand upper bound) x $MAX_HOURS h = up to \$$est"
  if [ "$CLOUD" = eks ]; then
    local spot="$EST_EKS_SPOT_PER_HOUR"
    if [ "$NODES" = xlarge ]; then spot="$EST_EKS_XL_SPOT_PER_HOUR"; fi
    say "  expected with Spot nodes: about \$$spot/hour (the EKS control plane, \$0.10/hour, is fixed)"
  fi
  say "  list-price estimates from memory, not read from a price page; check before relying on them"
  if gt "$est" "$MAX_USD"; then
    die "estimated worst case \$$est exceeds --max-usd $MAX_USD; lower --max-hours or raise --max-usd"
  fi
}

# --- preflight ---------------------------------------------------------------
need() { command -v "$1" >/dev/null 2>&1 || die "missing required tool: $1"; }

preflight() {
  if [ "$DRY_RUN" = 1 ]; then
    say "+ preflight: terraform kubectl helm jq curl python3 openssl, the cloud CLI and a live login"
    return 0
  fi
  need "${TF[${#TF[@]} - 1]}"
  need kubectl; need helm; need jq; need curl; need python3; need openssl
  case "$CLOUD" in
    eks)
      need aws
      aws sts get-caller-identity >/dev/null 2>&1 || die "no AWS login. Run: ! aws sso login   (or export AWS_PROFILE)"
      ACCOUNT="$(aws sts get-caller-identity --query Account --output text)"
      say "AWS account: $ACCOUNT  (the run creates and destroys resources here)"
      ;;
    aks)
      need az
      az account show >/dev/null 2>&1 || die "no Azure login. Run: ! az login"
      [ -n "$SUBSCRIPTION" ] || SUBSCRIPTION="$(az account show --query id -o tsv)"
      say "Azure subscription: $SUBSCRIPTION"
      ;;
  esac
  load_cloud_creds
  if [ -f "$SECRETS_FILE" ]; then
    local mode
    mode="$(stat -f %Lp "$SECRETS_FILE" 2>/dev/null || stat -c %a "$SECRETS_FILE")"
    [ "$mode" = 600 ] || say "warning: $SECRETS_FILE is mode $mode; it should be 600"
  fi
}

# Static cloud keys are the fallback when SSO is not possible. Only these names are
# taken from your secrets file, only if not already set, and never printed.
load_cloud_creds() {
  [ -f "$SECRETS_FILE" ] || return 0
  local name val
  for name in AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN AWS_PROFILE; do
    if [ -z "${!name:-}" ]; then
      val="$( (set +x; . "$SECRETS_FILE" >/dev/null 2>&1; printf '%s' "${!name:-}") )"
      if [ -n "$val" ]; then export "$name=$val"; fi
    fi
  done
}

# The only other secret read from secrets.env is an optional model key for the mission step.
OPENROUTER_KEY=""
load_model_key() {
  if [ "$DRY_RUN" = 0 ] && [ -f "$SECRETS_FILE" ]; then
    OPENROUTER_KEY="$( (set +x; . "$SECRETS_FILE" >/dev/null 2>&1; printf '%s' "${OPENROUTER_API_KEY:-}") )"
  fi
}

# --- watchdog: --max-hours is enforced, not advisory --------------------------------
start_watchdog() {
  local secs parent
  secs="$(awk -v h="$MAX_HOURS" 'BEGIN{printf "%d", h*3600}')"
  parent=$$
  (
    sleep "$secs" &
    sp=$!
    trap 'kill "$sp" 2>/dev/null; exit 0' TERM
    if wait "$sp"; then
      printf 'run.sh: --max-hours reached; tearing down\n' >&2
      kill -TERM "$parent"
    fi
  ) &
  WATCHDOG_PID=$!
}
stop_watchdog() {
  if [ -n "$WATCHDOG_PID" ]; then kill "$WATCHDOG_PID" 2>/dev/null || true; fi
  WATCHDOG_PID=""
}

on_exit() {
  local rc=$?
  trap - EXIT INT TERM
  stop_watchdog
  if [ "$TEARDOWN_ON_EXIT" = 1 ]; then
    teardown || rc=3
  fi
  exit "$rc"
}

# shellcheck source=lib/sweep.sh
. "$HERE/lib/sweep.sh"
# shellcheck source=lib/install.sh
. "$HERE/lib/install.sh"
# shellcheck source=lib/iamcheck.sh
. "$HERE/lib/iamcheck.sh"
# shellcheck source=lib/smoke.sh
. "$HERE/lib/smoke.sh"

# --- teardown -------------------------------------------------------------------
# The verdict is the sweep's, not terraform's: destroy can fail noisily after
# everything is gone, and can succeed while something it never knew about remains.
teardown() {
  set +e
  loud "TEARDOWN of $RUN_ID ($CLOUD): workloads, terraform destroy, then a sweep by tag"
  local rc=0 attempt
  uninstall_workloads
  # tfvars exist once an apply was attempted, and a partial apply may have created
  # resources before failing, so destroy whenever one was attempted. Destroying an empty
  # state is a harmless no-op.
  if [ "$DRY_RUN" = 1 ] || [ -f "$RUN_DIR/terraform.tfvars.json" ]; then
    for attempt in 1 2; do
      if tf destroy -auto-approve -input=false -state="$RUN_DIR/terraform.tfstate" -var-file="$RUN_DIR/terraform.tfvars.json"; then
        break
      fi
      say "terraform destroy failed (attempt $attempt)"
      if [ "$attempt" = 1 ]; then sleep 30; fi
    done
  else
    say "no terraform inputs for $RUN_ID: no apply was ever attempted from this machine"
  fi
  sweep || rc=3
  if [ "$rc" = 0 ]; then
    if [ "$DRY_RUN" = 1 ]; then
      loud "DRY RUN: nothing was checked or deleted."
    else
      loud "TEARDOWN VERIFIED: nothing tagged avaloka-test=$RUN_ID remains."
    fi
    if [ "$DRY_RUN" = 0 ]; then date -u +%FT%TZ >"$RUN_DIR/TORN-DOWN"; fi
  else
    loud "TEARDOWN INCOMPLETE for $RUN_ID: resources may still be BILLING." \
      "See the list above. Delete them in the console, then re-run: run.sh down --run-id $RUN_ID --cloud $CLOUD"
    if [ "$DRY_RUN" = 0 ]; then date -u +%FT%TZ >"$RUN_DIR/TEARDOWN-FAILED"; fi
  fi
  return "$rc"
}

# --- commands ---------------------------------------------------------------------
new_run() {
  local stamp
  stamp="$(date -u +%d%H%M)"
  RUN_ID="avt-${stamp}-$(openssl rand -hex 2)"
  RUN_DIR="$STATE_ROOT/$RUN_ID"
  STARTED="$(date -u +%s)"
  EXPIRES="$(python3 -I -c 'import sys,datetime as d; print((d.datetime.now(d.timezone.utc)+d.timedelta(hours=float(sys.argv[1])+1)).strftime("%Y-%m-%dT%H-%M-%SZ"))' "$MAX_HOURS")"
  if [ "$DRY_RUN" = 1 ]; then
    say "+ mkdir -m 700 $RUN_DIR   (the run id would be $RUN_ID)"
    return 0
  fi
  mkdir -p -m 700 "$RUN_DIR"
  : >"$RUN_DIR/run.env"
  chmod 600 "$RUN_DIR/run.env"
  save_env CLOUD "$CLOUD"; save_env RUN_ID "$RUN_ID"; save_env REGION "$REGION"
  save_env MAX_HOURS "$MAX_HOURS"; save_env MAX_USD "$MAX_USD"; save_env EXPIRES "$EXPIRES"
  save_env STARTED "$STARTED"; save_env SUBSCRIPTION "$SUBSCRIPTION"
}

write_tfvars() {
  local cidr
  capture cidr "203.0.113.7" curl -fsS -m 15 https://checkip.amazonaws.com
  cidr="$(printf '%s' "$cidr" | tr -d '[:space:]')/32"
  say "The Kubernetes API endpoint will admit only $cidr"
  if [ "$DRY_RUN" = 1 ]; then
    say "+ write $RUN_DIR/terraform.tfvars.json (run_id, region, expiry, caller_cidr, max_usd, alert_email; mode 600)"
    return 0
  fi
  local start
  start="$(date -u +%Y-%m-01T00:00:00Z)"
  if [ "$CLOUD" = eks ]; then
    jq -n --arg r "$RUN_ID" --arg reg "$REGION" --arg e "$EXPIRES" --arg c "$cidr" --argjson m "$MAX_USD" \
      --arg mail "$ALERT_EMAIL" --arg k "$K8S_VERSION" --arg cap "$CAPACITY" --arg nodes "$NODES" \
      '{run_id:$r,region:$reg,expires_at:$e,caller_cidr:$c,max_usd:$m,alert_email:$mail,capacity_type:$cap}
       + (if $nodes=="xlarge" then {node_instance_types:["t3.xlarge","t3a.xlarge","m5.xlarge","m5a.xlarge"]} else {} end)
       + (if $k=="" then {} else {kubernetes_version:$k} end)' >"$RUN_DIR/terraform.tfvars.json"
  else
    jq -n --arg r "$RUN_ID" --arg loc "$REGION" --arg e "$EXPIRES" --arg c "$cidr" --argjson m "$MAX_USD" \
      --arg mail "$ALERT_EMAIL" --arg k "$K8S_VERSION" --arg sub "$SUBSCRIPTION" --arg s "$start" \
      '{run_id:$r,location:$loc,subscription_id:$sub,expires_at:$e,caller_cidr:$c,max_usd:$m,budget_start:$s,alert_email:$mail}
       + (if $k=="" then {} else {kubernetes_version:$k} end)' >"$RUN_DIR/terraform.tfvars.json"
  fi
  chmod 600 "$RUN_DIR/terraform.tfvars.json"
}

cmd_up() {
  if [ "$CLOUD" = eks ] && [ -z "$REGION" ]; then REGION="us-east-2"; fi
  [ -n "$REGION" ] || die "--region (eks) or --location (aks) is required: you choose it"
  [ -n "$ALERT_EMAIL" ] || die "--alert-email is required: the budget alarm needs somewhere to go"
  check_caps
  preflight
  if [ "$ASSUME_YES" = 0 ] && [ "$DRY_RUN" = 0 ]; then
    local ans
    printf 'Create a %s cluster in %s (%s) for up to %s h (<= $%s)? [y/N] ' "$CLOUD" "$REGION" "${ACCOUNT:+AWS account $ACCOUNT}${SUBSCRIPTION:+Azure subscription $SUBSCRIPTION}" "$MAX_HOURS" "$MAX_USD" >&2
    read -r ans
    [ "$ans" = y ] || die "not confirmed"
  fi
  new_run
  trap on_exit EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM
  start_watchdog
  TEARDOWN_ON_EXIT=1 # from here on, any failure destroys whatever exists
  write_tfvars
  tf init -input=false
  tf apply -auto-approve -input=false -state="$RUN_DIR/terraform.tfstate" -var-file="$RUN_DIR/terraform.tfvars.json"
  record_outputs
  connect_cluster
  install_stack
}

past_deadline() {
  [ "$DRY_RUN" = 1 ] && return 1
  local now elapsed
  now="$(date -u +%s)"
  elapsed=$((now - STARTED))
  awk -v e="$elapsed" -v h="$MAX_HOURS" 'BEGIN{exit !(e > h*3600)}'
}

cmd_test() {
  load_run
  [ -n "$MAX_HOURS" ] && [ -n "$MAX_USD" ] || die "the run state records no caps; refusing"
  preflight
  trap on_exit EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM
  if [ "$KEEP" = 0 ]; then TEARDOWN_ON_EXIT=1; fi
  if past_deadline; then
    say "run $RUN_ID is past its --max-hours: tearing it down instead of testing"
    TEARDOWN_ON_EXIT=1
    exit 4
  fi
  start_watchdog
  connect_cluster
  smoke_all
}

cmd_down() {
  load_run
  preflight
  teardown
}

cmd_all() {
  local rc=0
  cmd_up
  smoke_all || rc=$?
  # on_exit runs the verified teardown (unless --keep); the smoke result is the exit code.
  if [ "$KEEP" = 1 ]; then TEARDOWN_ON_EXIT=0; fi
  exit "$rc"
}

cmd_status() {
  if [ -n "$RUN_ID" ]; then
    load_run
    if [ "$DRY_RUN" = 1 ]; then
      say "+ show $RUN_DIR/run.env, elapsed time and the spend estimate"
    else
      local now elapsed rate
      now="$(date -u +%s)"
      elapsed=$((now - STARTED))
      rate="$(hourly)"
      printf 'run %s on %s: %s s elapsed, about $%s so far (upper bound); caps %s h / $%s; expires %s\n' \
        "$RUN_ID" "$CLOUD" "$elapsed" "$(awk -v e="$elapsed" -v r="$rate" 'BEGIN{printf "%.2f", e/3600*r}')" "$MAX_HOURS" "$MAX_USD" "$EXPIRES"
      if [ -f "$RUN_DIR/TORN-DOWN" ]; then echo "torn down at $(cat "$RUN_DIR/TORN-DOWN")"; fi
      if [ -f "$RUN_DIR/TEARDOWN-FAILED" ]; then echo "TEARDOWN FAILED at $(cat "$RUN_DIR/TEARDOWN-FAILED"): run 'down' again"; fi
    fi
  else
    run ls -1 "$STATE_ROOT"
  fi
  if [ -n "$CLOUD" ]; then list_tagged_any; fi
}

# --- dispatch ---------------------------------------------------------------------
case "$CMD" in
  estimate)
    check_caps
    say "(no resources were created)"
    ;;
  up)
    cmd_up
    TEARDOWN_ON_EXIT=0
    stop_watchdog
    loud "Cluster $RUN_ID is UP and billing up to \$$(hourly)/hour until you run:" \
      "run.sh down --run-id $RUN_ID" "It expires (tag avaloka-expires) at $EXPIRES."
    ;;
  all) cmd_all ;;
  test) cmd_test ;;
  down) cmd_down ;;
  status) cmd_status ;;
  iam-check) iam_check ;;
esac
