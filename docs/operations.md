# Operating Avaloka

What you touch once Avaloka is running and you want it to keep running:
experiment tracking, where artefacts go, serving a trained model, and the
failures that are worth recognising on sight.

**Scope.** The open-source edition targets **a laptop or a small Kubernetes
cluster you run yourself**, and everything here is written for that. It is what
we test. Larger deployments — provisioned and autoscaled clusters, managed
tracking databases, scheduled cloud workloads, multi-tenant isolation — are
what the commercial editions are for: see [avaloka.ai](https://avaloka.ai) or
email **[support@avaloka.ai](mailto:support@avaloka.ai)**.

You run the open-source edition at your own risk. Support is community and
best-effort.

**Related:** [Install](INSTALL.md) · [Kubernetes deployment](deployment.md) ·
[Architecture](architecture.md) · [Testing](testing.md) · [API](api.md) ·
[Editions](EDITIONS.md)

---

## Experiment tracking (MLflow)

A local MLflow server is enough for everything the open-source edition does,
and it is the default.

```bash
mlflow server \
  --backend-store-uri sqlite:///mlflow.db \
  --default-artifact-root ./mlruns \
  --host 127.0.0.1 --port 5000
```

Point Avaloka at it:

```bash
export MLFLOW_TRACKING_URI="http://127.0.0.1:5000"
```

The UI is then at `http://localhost:5000` — runs, metrics, parameters and
registered models.

MLflow is pinned at `3.14.0` (`requirements.txt`). To keep experiment history
on a shared Postgres instead of SQLite, set
`MLFLOW_BACKEND_STORE_URI` to a Postgres URL and
`MLFLOW_DEFAULT_ARTIFACT_ROOT` to a path or bucket both the server and the
workers can reach. That is as far as this guide goes; running tracking against
a managed cloud database with the availability and backup story that implies is
a commercial deployment concern.

---

## Where artefacts go

After every run Avaloka persists generated code, execution outputs and
visualization configs in the background.

| Setting | What it does |
| --- | --- |
| `GCS_BUCKET` (or `GCS_BUCKET_NAME`) | The bucket `app/core/settings.py:10` actually reads. |
| `AVALOKA_SIGNED_URL_EXPIRY_MINUTES` | Lifetime of the signed URLs the UI uses to fetch artefacts. Default **15** (`app/services/persistence_service.py:43`). |
| `GITHUB_SYSTEM_TOKEN`, `GITHUB_JOB_REGISTRY_REPO` | Optional: push job definitions to a registry repo. The repo defaults to `avaloka/avaloka-job-registry` (`persistence_service.py:40`). |
| `AVALOKA_JOB_REGISTRY_WRITE_JSON` | Set to `false` to stop writing the job-definition JSON (`persistence_service.py:41`). |

> `AVALOKA_ASSET_BUCKET` appears in `.env.example:129` and earlier revisions of
> this page, but **no code reads it** — a repo-wide search finds it only in
> `.env.example` and documentation. Setting it has no effect. The destination is
> resolved through `IBlobStore` / `_store_from_connection_uri`, with
> `GCS_BUCKET` as the setting for the GCS path.

> A local MinIO bucket used to be the natural local-first destination. The
> chart's MinIO images cannot be pulled right now
> ([deployment.md §2](deployment.md#2-quick-start-local-kind)), so on a local
> cluster there is no working in-cluster bucket until you mirror those images or
> point at a store you run.

Retrieval is through the API rather than the store directly:

```bash
curl localhost:9000/api/assets/<session_id>        # signed URLs for this session
curl localhost:9000/api/assets/<session_id>/code   # generated code
curl localhost:9000/api/assets/<session_id>/output # execution outputs
curl localhost:9000/api/assets/<session_id>/job    # job definition
```

Note the `/api` prefix (`app/api/server.py:8783-8924`); `/assets/<id>` without
it is not a route.

Persistence is **non-blocking** — it runs as a background task and never fails
the conversation turn. It retries with exponential backoff (3 attempts,
0s → 2s → 4s); a final failure surfaces in session state as `persist_errors`
rather than being swallowed.

---

## Lineage

Avaloka records which dataset each result was derived from, which columns it
has, which were flagged as personal data, and which models were trained on it.
"Where did this come from?" in chat reads that graph.

It is stored in Postgres, in four `lineage_*` tables created on first use.

| Variable | Meaning |
|---|---|
| `AVALOKA_LINEAGE_DB_URL` | Where lineage is stored. Optional. |
| `POSTGRES_URL` | Used when the variable above is unset. |
| `AVALOKA_LINEAGE` | `off` disables lineage even when a database is configured. |

With neither URL set, lineage is **off**: nothing is recorded, provenance
questions answer "unavailable", and one warning is logged per process. There is
no local-file fallback, deliberately. The API and the LangGraph server are
separate processes that each record lineage, and a file per process means each
answers only for what it recorded itself. For a single-process install without
Postgres, say so explicitly: `AVALOKA_LINEAGE_DB_URL=sqlite:////var/lib/avaloka/lineage.db`.

On Helm the default install needs nothing: `postgres.enabled=true` already
gives every pod `POSTGRES_URL`. `lineage.databaseUrl` points it elsewhere and
`lineage.enabled=false` switches it off.

Every row belongs to the user who produced it, and no query crosses users, so
one colleague cannot see another's lineage even within an organisation. File
names are stored as written. Column names are stored as salted digests with the
plaintext in `lineage_name_vault`; both live in the same database, so treat
that database as holding your users' schemas.

If the database is unreachable, analyses are unaffected: lineage is skipped,
one warning is logged, and the store is retried every 60 seconds.

## Serving a trained model

MTA v1 trains locally with PyTorch, exports ONNX, and records to MLflow. MTA v2
trains distributed on Ray and can stand up a containerized inference service.

**Both are open-source capabilities.** Train, register and serve models on
your laptop or your own Ray cluster, with full MLflow tracking and the model
registry. Set `INFERENCE_SERVICE_DOCKER_IMAGE` to the image to serve and deploy
it to the cluster your `kubeconfig` points at.

What is commercial is *scheduling that work onto a cloud cluster Avaloka
provisioned* — the managed path where Avaloka creates the cluster, stands up a
cloud API gateway, and handles client API keys and gateway URLs for you. The
open-source distribution refuses to provision managed cloud infrastructure, via
the `cloud_provisioning` gate in `get_provider()`; see
[deployment.md → A cluster you already run](deployment.md#4-a-cluster-you-already-run)
for where that gate lives and the one case where it is absent, and
[EDITIONS.md](EDITIONS.md) for the capability split.

---

## Backfilling Celery task results

Task results are durable in Postgres (`public.celery_task_results`) and cached
in Redis for `CELERY_RESULT_EXPIRES` seconds. An install upgraded from a
version that kept results in Redis only, with no expiry, still holds those
old results in Redis. `scripts/ops/backfill_celery_results.py` copies each one
to Postgres as a summary (no messages, arguments, inline output or traceback
text), reads the row back, and only then gives the Redis key a TTL.

Before you start: the migration `20261117120000_celery_task_results` must be
applied. The script refuses to run (exit 2, nothing changed) without it, and
without Redis or Postgres credentials.

- **Dry run first.** It is the default and changes nothing; it prints counts
  only (keys scanned, already with a TTL, would be backed up, unfinished).
- **Then the real run** with `--apply` (also spelled `--no-dry-run`). Exit 0
  when every row verified; 1 when any did not (those keys keep no TTL; re-run).
- **Re-run at any time.** Rows are upserted by task id and a key gets its TTL
  only after its row verifies, so an interrupted run is resumed by running it
  again. `--limit N` backs up N keys (a canary); `--batch N` sets the SCAN batch.
- It only ever reads `celery-task-meta-*`. Broker, scheduler and session keys
  are never read or changed. Large results are read in 1 MiB chunks.

**From a running pod** (the api and celery pods have the credentials):

```bash
kubectl -n <namespace> exec deploy/<release>-celery -- python /app/scripts/ops/backfill_celery_results.py
kubectl -n <namespace> exec deploy/<release>-celery -- python /app/scripts/ops/backfill_celery_results.py --apply --limit 50
kubectl -n <namespace> exec deploy/<release>-celery -- python /app/scripts/ops/backfill_celery_results.py --apply
```

**As a one-shot Job** (chart value `ops.backfillCeleryResults`, off by default):

```bash
helm upgrade <release> deploy/helm/avaloka -n <namespace> <your usual -f/--set flags> \
  --set ops.backfillCeleryResults.enabled=true                       # dry run
kubectl -n <namespace> logs job/<release>-backfill-celery-results-<revision>
helm upgrade <release> deploy/helm/avaloka -n <namespace> <your usual -f/--set flags> \
  --set ops.backfillCeleryResults.enabled=true --set ops.backfillCeleryResults.apply=true
```

Each enabled upgrade creates one Job named after the release revision; turn
the value off again on the next upgrade.

## Ray cost controls

A RayCluster that nobody deletes bills for as long as it exists, and on GKE
Autopilot a pod that cannot pull its image is billed too. The shared cluster
(`ray:` in the chart) is managed by the idle reaper. The paths below create
clusters of their own, and each now has a cap, an expiry and a reaper. All
settings are under `rayCost:` in `deploy/helm/avaloka/values.yaml`.

| Path | Created by | Guard |
|---|---|---|
| Per-job clusters on the trainer GKE cluster (opt-in, `AVALOKA_ALLOW_LEGACY_RAY_CLUSTER=1`) for training and batch inference | `RayTrainer`, `InferenceInterface` | `maxClustersPerUser` (2) and `maxClustersTotal` (6) refuse a new cluster with an error naming what is running; every cluster is labelled and annotated; the reaper (below) |
| Per-user clusters (`RAY_PER_USER_CLUSTERS=1`) | `app/infra/user_ray_clusters.py` | `userClusterMaxTotal` (20); idle deletion after `RAY_USER_CLUSTER_IDLE_MINUTES` (60); an unready, unused cluster is deleted after `userClusterStuckMinutes` (30) |
| Shared cluster | the chart | unchanged: workers to zero after 2 h idle |

**Workers scale to zero.** Per-job clusters start with `minReplicas: 0`
(`minWorkers`), so the autoscaler removes every idle worker after
`RAY_TRAINER_WORKER_IDLE_S` (600 s) and adds them back when a job needs them.

**The image must exist.** Before a cluster is created the configured image
(`RAY_TRAINING_DOCKER_URI`, `RAY_INFERENCE_DOCKER_URI`, `RAY_USER_CLUSTER_IMAGE`)
is looked up in its registry with one manifest request. A definite "not found"
stops the job with a message naming the setting. A registry that cannot be
reached or authenticated to is not an error: the creation goes ahead and the
two checks below catch a bad image later. Turn the lookup off with
`imagePreflight: false` (air-gapped installs). Creation itself also gives up,
and deletes the cluster, if a pod sits in `ImagePullBackOff` for
`pullBackoffSeconds` (300) or the cluster is not Ready after
`readyTimeoutSeconds` (900).

**The reaper** is a Celery beat task (`reap-legacy-trainer-clusters`, every
`RAY_LEGACY_REAP_EVERY_S`, 600 s), not a CronJob: the worker already runs beat,
and it reaches the trainer cluster with the same Google credentials the
provisioner uses. It does nothing unless the legacy path is switched on. It
deletes a per-job cluster that is past its expiry (set when a job ends,
`ttlSeconds`), older than `maxAgeHours` (24), or has a pod stuck pulling its
image for `stuckMinutes` (20), then removes the empty `ray-trainer-*` /
`ray-inference-*` namespace. Clusters from before the labels existed are found by
their namespace name.

**First deploy is report-only.** `legacyReaperDryRun` defaults to `true`: the
worker log shows `[ray-guard] would delete <namespace>/<cluster>: <reason>` and
nothing is deleted. Read a few cycles, then set it to `false`. Until then the
caps and the creation-time checks are already live.

To see what the reaper would act on without waiting: look for
`[ray-guard]` lines in the Celery worker log.

## Troubleshooting

**MLflow database migration errors.** A schema left behind by a different
MLflow version. Drop the version table and let it re-migrate:

```bash
python -c "
import sqlite3
conn = sqlite3.connect('mlflow.db')
conn.execute('DROP TABLE IF EXISTS alembic_version')
conn.commit()
"
```

**MLflow artifacts are not saving.**

- `MLFLOW_DEFAULT_ARTIFACT_ROOT` must be set in the server's environment, not
  only the client's
- The path or bucket must be writable by the MLflow server process
- The MLflow UI shows the resolved artifact URI per run — check it matches what
  you set

**Asset persistence failures.**

- Confirm `GCS_BUCKET` (or the connection URI for your store) is set and
  reachable — not `AVALOKA_ASSET_BUCKET`, which nothing reads
- Check `persist_errors` in session state; failures are reported there rather
  than raised
- Remember writes are backgrounded — an artefact may appear a moment after the
  answer does

**The inference service will not start.**

- `INFERENCE_SERVICE_DOCKER_IMAGE` must be pullable from the cluster, not just
  from your laptop. On `kind`, side-load it: `kind load docker-image <image>`
- `InferenceServiceManager.stop_inference_service(mlflow_run_id)` cleans up a
  stale deployment (`app/agents/mta_v2/inference_service_manager.py:89`); the
  API exposes it too (`app/api/server.py:8599`)

**Leftover files after a training run.**

```bash
find . -name "*.pth" -o -name "*.onnx" -o -name "temp*"
```

Tests clean up after themselves; interrupted runs may not.

---

## When you have outgrown this

Autoscaling node pools, provisioned clusters, scheduled cloud workloads, cost
controls, multi-tenant isolation and an SLA are not open-source capabilities,
and this guide will not get you there. That is a deliberate boundary, not a
gap we forgot: [avaloka.ai](https://avaloka.ai), or
**[support@avaloka.ai](mailto:support@avaloka.ai)**.
