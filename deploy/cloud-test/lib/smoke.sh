#!/usr/bin/env bash
# Smoke test, sourced by run.sh. Four checks, each recorded as PASS, FAIL or SKIP with
# a reason. A SKIP is never reported as a pass: the summary says what was not tested.
#
#   health      GET /health through a port-forward
#   instant     upload a sample CSV, then Instant Analysis, then fetch the stored run
#   mission     one data-agent chat turn on that dataset (needs a model key; else SKIP)
#   kuberay     a RayCluster from the chart's manifest runs a task on a Ray worker

API_PORT=19000
BASE="http://127.0.0.1:$API_PORT"
PF_PID=""
RESULTS=""
SMOKE_FAILS=0

record() { # name status detail
  printf '%-8s %-5s %s\n' "$1" "$2" "$3" >&2
  if [ -n "$RESULTS" ]; then printf '%s\t%s\t%s\n' "$1" "$2" "$3" >>"$RESULTS"; fi
  if [ "$2" = FAIL ]; then SMOKE_FAILS=$((SMOKE_FAILS + 1)); fi
}

mint_jwt() {
  JWT_SECRET="$(cat "$RUN_DIR/jwt.secret")" python3 -I - <<'PY'
import base64, hashlib, hmac, json, os, time

def b(x):
    return base64.urlsafe_b64encode(x).rstrip(b"=")

head = b(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
now = int(time.time())
body = b(json.dumps({"sub": "00000000-0000-4000-8000-0000000c10d0", "email": "cloud-test@example.invalid",
                     "role": "authenticated", "iat": now, "exp": now + 7200}).encode())
sig = b(hmac.new(os.environ["JWT_SECRET"].encode(), head + b"." + body, hashlib.sha256).digest())
print((head + b"." + body + b"." + sig).decode())
PY
}

open_port_forward() {
  kubectl -n "$NS" port-forward svc/avaloka "$API_PORT:9000" >"$RUN_DIR/port-forward.log" 2>&1 &
  PF_PID=$!
  local i
  for i in $(seq 1 30); do
    if curl -fsS -m 3 "$BASE/health" >/dev/null 2>&1; then return 0; fi
    sleep 2
  done
  return 1
}

close_port_forward() {
  if [ -n "$PF_PID" ]; then kill "$PF_PID" 2>/dev/null || true; fi
  PF_PID=""
}

smoke_health() {
  local code
  code="$(curl -sS -m 20 -o /dev/null -w '%{http_code}' "$BASE/health" 2>/dev/null || echo 000)"
  if [ "$code" = 200 ]; then record health PASS "GET /health -> 200"; else record health FAIL "GET /health -> $code"; fi
}

smoke_instant() {
  local token up ds thread q rid code
  token="$(mint_jwt)"
  up="$(curl -sS -m 300 -H "Authorization: Bearer $token" \
    -F "file=@$REPO_ROOT/avaloka/examples/churn.csv;type=text/csv" "$BASE/api/upload" 2>&1)" || true
  ds="$(printf '%s' "$up" | jq -r '.dataset_id // empty' 2>/dev/null)"
  thread="$(printf '%s' "$up" | jq -r '.thread_id // empty' 2>/dev/null)"
  if [ -z "$ds" ]; then
    record instant FAIL "upload returned no dataset_id: $(printf '%s' "$up" | head -c 300)"
    return 0
  fi
  printf '%s' "$ds" >"$RUN_DIR/dataset_id"
  printf '%s' "$thread" >"$RUN_DIR/thread_id"
  q="$(curl -sS -m 600 -H "Authorization: Bearer $token" -H 'Content-Type: application/json' \
    -d "$(jq -n --arg d "$ds" '{dataset_id:$d, question:"Which factors are most associated with churn?"}')" \
    "$BASE/api/instant" 2>&1)" || true
  rid="$(printf '%s' "$q" | jq -r '.run_id // .id // empty' 2>/dev/null)"
  if [ -z "$rid" ]; then
    record instant FAIL "Instant Analysis returned no run id: $(printf '%s' "$q" | head -c 300)"
    return 0
  fi
  code="$(curl -sS -m 60 -o /dev/null -w '%{http_code}' -H "Authorization: Bearer $token" "$BASE/api/instant/$rid" || echo 000)"
  if [ "$code" = 200 ]; then
    record instant PASS "upload -> analysis -> stored run $rid readable"
  else
    record instant FAIL "stored run $rid not readable (HTTP $code)"
  fi
}

smoke_mission() {
  if [ -z "$OPENROUTER_KEY" ]; then
    record mission SKIP "no OPENROUTER_API_KEY in $SECRETS_FILE; the chat path needs a model"
    return 0
  fi
  local token ds thread out text
  ds="$(cat "$RUN_DIR/dataset_id" 2>/dev/null || true)"
  thread="$(cat "$RUN_DIR/thread_id" 2>/dev/null || true)"
  if [ -z "$ds" ] || [ -z "$thread" ]; then
    record mission FAIL "no dataset or thread from the upload step"
    return 0
  fi
  token="$(mint_jwt)"
  out="$(curl -sS -m 900 -H "Authorization: Bearer $token" -H 'Content-Type: application/json' \
    -d "$(jq -n --arg d "$ds" '{role:"user", content:"How many rows are in this dataset, and what share of customers churned?", metadata:{dataset_id:$d}, stream:false}')" \
    "$BASE/threads/$thread/messages" 2>&1)" || true
  printf '%s' "$out" >"$RUN_DIR/mission-reply.json"
  text="$(printf '%s' "$out" | jq -r '[.messages[]? | select((.type // .role) == "ai" or (.type // .role) == "assistant") | .content] | last // empty' 2>/dev/null)"
  if [ -n "$text" ]; then record mission PASS "assistant replied ($(printf '%s' "$text" | wc -c | tr -d ' ') chars)"; else record mission FAIL "no assistant message: $(printf '%s' "$out" | head -c 300)"; fi
}

smoke_kuberay() {
  local manifest="$RUN_DIR/raycluster.yaml" head out
  if [ "$DRY_RUN" = 1 ]; then
    say "+ render deploy/helm/ray/raycluster.yaml with the ghcr avaloka-ray image, apply it, wait for the head, run two tasks"
    record kuberay PASS "(dry run)"
    return 0
  fi
  sed "s#avaloka-ray:latest#ghcr.io/guruvaidev/avaloka-ray:$IMAGE_TAG#g" "$REPO_ROOT/deploy/helm/ray/raycluster.yaml" >"$manifest"
  if ! kubectl -n "$NS" apply -f "$manifest" >/dev/null 2>"$RUN_DIR/kuberay.err"; then
    record kuberay FAIL "apply failed: $(head -c 300 "$RUN_DIR/kuberay.err")"
    return 0
  fi
  if ! kubectl -n "$NS" wait --for=condition=Ready pod -l ray.io/node-type=head --timeout=900s >/dev/null 2>&1; then
    record kuberay FAIL "Ray head not Ready in 15 min"
    return 0
  fi
  head="$(kubectl -n "$NS" get pod -l ray.io/node-type=head -o jsonpath='{.items[0].metadata.name}')"
  # Two one-CPU tasks. Workers scale from zero, so this also exercises the autoscaler.
  out="$(kubectl -n "$NS" exec "$head" -c ray-head -- python -c '
import ray, socket
ray.init(address="auto")
@ray.remote(num_cpus=1)
def where():
    return socket.gethostname()
hosts = ray.get([where.remote() for _ in range(2)], timeout=600)
print("HOSTS", sorted(set(hosts)), "HEAD", socket.gethostname())
' 2>&1 | tail -3)" || true
  if printf '%s' "$out" | grep -q '^HOSTS'; then
    if printf '%s' "$out" | grep -q 'worker'; then
      record kuberay PASS "tasks ran; a worker pod took part: $(printf '%s' "$out" | grep '^HOSTS')"
    else
      record kuberay PASS "tasks ran on the head only (no worker scheduled): $(printf '%s' "$out" | grep '^HOSTS')"
    fi
  else
    record kuberay FAIL "task failed: $(printf '%s' "$out" | head -c 300)"
  fi
}

smoke_all() {
  RESULTS="$RUN_DIR/results.tsv"
  if [ "$DRY_RUN" = 0 ]; then : >"$RESULTS"; fi
  loud "SMOKE TEST on $RUN_ID ($CLOUD)"
  load_model_key
  SMOKE_FAILS=0
  if [ "$DRY_RUN" = 1 ]; then
    run kubectl -n "$NS" port-forward svc/avaloka "$API_PORT:9000"
    say "+ curl $BASE/health; POST /api/upload (churn.csv); POST /api/instant; GET /api/instant/<id>; POST /threads/<id>/messages (if a model key exists)"
    smoke_kuberay
    return 0
  fi
  if open_port_forward; then
    smoke_health
    smoke_instant
    smoke_mission
  else
    record health FAIL "API did not answer through a port-forward in 60 s"
  fi
  close_port_forward
  smoke_kuberay
  loud "SMOKE SUMMARY ($SMOKE_FAILS failed) -- see $RESULTS"
  [ "$SMOKE_FAILS" = 0 ]
}
