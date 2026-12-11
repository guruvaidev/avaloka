## [1.0.1] — security fixes, with changed defaults and cost limits

A patch release of 1.0.0 that is mostly security and bug fixes but is **not
fixes only**. It closes the findings of a static-analysis scan of the 1.0.0
tree and moves past the advisories in the dependency set that have a fix. It
also changes some defaults and adds some limits, which you can notice without
having hit any bug:

- the default local model changes (the model and its download size are named
  under **Changed** below and in `docs/INSTALL.md`), so a local setup that
  relied on the old default needs the new model pulled;
- per-job and per-user Ray clusters are now capped, and unready or expired ones
  are cleaned up (the per-job cleanup only logs until you turn it on);
- the Helm chart sets explicit resource requests on the bundled Supabase pods
  and lowers a few others, and sets LangSmith tracing off;
- Milvus and `pymilvus` are removed. Layer 4 episodic memory is off by default,
  pgvector is an opt-in backend, and **data in an existing Milvus is no longer
  read**;
- the `dvc` package is no longer installed, and a licence notes file,
  `THIRD_PARTY_LICENSES.md`, is added.

Each is described under **Changed**, **Removed** or **Fixed** below. The Celery
pod's memory request and limit are unchanged. Upgrade by pulling the `1.0.1`
images or installing from the `v1.0.1` tag; no migration is needed unless you
ran Milvus, and no configuration change is required unless a note below says so.

**Intel Macs install through conda.** PyPI publishes no current ray or
cryptography for macOS x86_64, so there they come from conda-forge, with a
current PyTorch: create the environment in `scripts/environment-intel-mac.yml`,
activate it and run `scripts/install.sh` (see `docs/INSTALL.md`). Ray there is
2.57.0 rather than 2.56.0; it runs locally, but do not expect a `ray://`
connection from it to a 2.56.0 cluster. Linux (x86_64 and arm64) and Apple
silicon install as before.

### Security

- **Libraries no longer report usage to their vendors by default.** Earlier
  builds let installed libraries send usage data nobody had asked for: Daft (its
  version, the OS, Python version and CPU architecture, on every import and
  query), ONNX Runtime (usage events and a device identifier, to Microsoft),
  MLflow clients and the chart's tracking server, Ray heads started by KubeRay
  or `ray start` (usage reports to `usage-stats.ray.io`), `langgraph dev` from
  an image or a source checkout (a start report and a PyPI version check; the
  charts already stopped these), and the Kedro, DVC, Streamlit, Hugging Face and
  vLLM reporting switches. Daft's beacon carried no data, column names or file
  names; we did not inspect what the others put in theirs. They are now off in
  the packages, images, chart, Compose services and Ray pods; a value you set
  yourself is kept.
  [What each sent, what to set where you start a program yourself, and how to
  turn one back on](docs/privacy-and-egress.md#third-party-usage-beacons).
  Still made: Ray's cloud-metadata lookup to the link-local address, and model
  file downloads. We have not checked every library or third-party server image.
- **A placeholder turned LangSmith tracing on.** `.env.example` set
  `LANGSMITH_API_KEY` to a placeholder, and the LangGraph server turns tracing
  on for any non-empty key: a `.env` copied from it made `langgraph dev` send
  runs, prompts included, to `api.smith.langchain.com`, which refused them (403)
  after they had been sent. The line is now empty. **If you have a `.env`, empty
  that line** (or set a real key, if you want traces).
- **A local model had an OpenRouter backup attached.** With
  `INFERENCE_PROVIDER=local` (or `vllm`, `ollama`, `kind`; the per-role
  `INFERENCE_PROVIDER_<ROLE>` and per-agent `AVALOKA_<AGENT>_PROVIDER` forms
  too) and `OPENROUTER_API_KEY` set, a model name OpenRouter also knows
  (`openai/gpt-oss-20b`, `openai/gpt-oss-120b`, `openai/gpt-oss-safeguard-20b`,
  `qwen/qwen3.6-27b`, `groq/compound`, `groq/compound-mini`) got an OpenRouter
  backup holding the same prompt: the question, table schemas, sample rows,
  generated code. Other local model names, including the old default
  `qwen3:4b-instruct-2507-q4_K_M`, got none. In our tests of this release and of
  1.0.0, a failing local server did not set the backup off (HTTP 404, 408, 429,
  500 or 503, a refused or reset connection, a timeout, a name that does not
  resolve, a malformed reply): it answers to a raw transport `OSError`, which
  the model client normally wraps. Nothing else held the prompt back. A local
  model now gets no backup, whatever it is called and whichever keys are set.
  Roles you leave on a cloud provider keep theirs. The same applies to
  `INFERENCE_PROVIDER=openai` when its base URL is a loopback or private address
  or a bare service name. **On an older build**, set
  `AVALOKA_DISABLE_MODEL_FALLBACK=1` (it switches off every model fallback,
  cloud roles included) or unset `OPENROUTER_API_KEY`.
- **Two smaller ways out of a local setup.** The local provider no longer takes
  a hosted API's address from `OPENAI_API_BASE` (with no
  `INFERENCE_LOCAL_BASE_URL`, such a value sent every local request to that
  API); and `avaloka` no longer asks Claude to reword a managed run's summary,
  without `--llm`, when `INFERENCE_PROVIDER` names a local model.
- **No object-store request that nobody configured.** The data-transfer
  reviewer listed `s3://avaloka/...` when it loaded, on installs with no object
  store configured too, asking the cloud instance-metadata service for
  credentials first. It now does so only when `AVALOKA_SYSDOCS_PATH`,
  `AVALOKA_ARTIFACT_BUCKET`, `S3_ENDPOINT_URL` or `AWS_ENDPOINT_URL` is set.
  Nothing from your data was in that request.
- **Model server: a request could name any file on disk.** `POST
  /models/{run_id}/load` and `/predict` handed the body's `model_uri` to the
  loader, which treats anything that is not an MLflow or object-store URI as a
  local path, so a path such as `/etc/passwd` or a `file://` URI was opened by
  onnxruntime or `mlflow.pyfunc`. `run_id`, `registered_name` and `version`
  must now be plain MLflow identifiers; a filesystem URI is resolved, symlinks
  included, under `MODEL_SERVER_LOCAL_MODEL_ROOT` and refused with a 400 when
  it escapes, carries a `..` segment, or when no root is configured. The API
  only ever sends `models:/` and `runs:/` URIs, so nothing legitimate changes.
- **Inference service: `dataset_uri` is checked before anything is fetched.**
  `POST /inference` on the inference image passed the body's `dataset_uri`
  straight to an HTTP HEAD with redirects, to `os.path` calls and then to the
  loader, so from inside a cluster the metadata server, a Ray dashboard or a
  mounted service-account file were one request away. Object-store URIs pass
  through; `http(s)` must resolve to public addresses only (IPv4-mapped, NAT64,
  6to4 and Teredo forms unwrapped, every redirect hop checked by hand); SQL
  URLs may name private networks but never loopback, link-local or the metadata
  range; a filesystem path is served only from under
  `INFERENCE_LOCAL_DATA_ROOT` (unset: none is); `sqlite` and every other
  scheme are refused. A refusal is a 400 naming the reason, never the path.
- **Azure Blob store: account and container names must be bare labels.**
  `az://foo@bar/c` used to build `https://foo@bar.blob.core.windows.net/c`;
  the store now accepts only Azure's own account and container names and
  raises before any client is built.
- **MCP server: query grammar, key logging, error replies and SQL probes.**
  The Mongo pseudo-SQL grammar backtracked polynomially (`select` followed by
  2,000 spaces took 8.6 s, cubic in the padding, from any authenticated
  tenant); it now runs on whitespace-normalised text with no adjacent optional
  whitespace runs. The API key's first eight characters were logged on every
  request; the log carries a SHA-256 fingerprint and the key comparison is
  constant-time. `/call_tool` answered an unexpected failure with the raw
  exception text (a driver can quote the DSN, password included) and turned
  its own 400s into 500s; the reply names the tool and the detail goes to the
  server log with URL credentials masked. The registered `database_name` was
  interpolated into the table-count probe; it is a bound parameter now.
  Connection-test replies carried the driver's text; they carry the exception
  class and a plain reason. The Mongo tool refuses server-side JavaScript
  (`$where`, `$function`, `$accumulator`) and the write stages (`$out`,
  `$merge`) anywhere in a spec, and the SQL tool runs one statement per call:
  the first-word gate did not stop `SELECT 1; DROP TABLE t` on a batching
  driver.
- **Credential masks keep no characters.** The mask used for logging cloud
  connections kept the first and last four characters of any secret of 11–40
  characters "for debugging"; an AWS secret access key is exactly 40
  characters, so eight of them reached the INFO log on every connection lookup
  and bucket listing, and a service-account key already parsed to a dict passed
  through unmasked. The mask is a placeholder only. The inference cast warning
  quoted the offending row cell (customer data); it names the value's type.
- **The Docker data-transfer runner's GCS key file is owner-only and removed.**
  The tenant's service-account key was written under the host's working
  directory with the default mode and never removed, so it outlived the
  transfer and was readable by every local user. It is written `0600` and
  unlinked when the run ends, including when the Docker daemon is down. The
  data-transfer agent's abort log no longer quotes table and file names.
- **Linear regular expressions.** Four patterns were quadratic or worse on
  crafted input: the planner's `sample:` prefix (about 58 s on 50k spaces), the
  visualization agent's percentage pattern (4 s at 10k zeros), the Ray job
  runner's manifest metadata pattern (minutes at 18 blank indented lines) and
  the UI's upload-review marker pattern (a 194-character filename took 41 s in
  the browser). Each is rewritten to a linear form that accepts the same
  language, checked against the old pattern on generated inputs.
- **The web UI published in-cluster addresses into its page.** Anyone who could
  open the page, signed in or not, could read from `window.__ENV__` the UI
  server's `API_BASE` (the chart sets it to the API's in-cluster DNS name) and,
  where they were set, `SUPABASE_INCLUSTER_URL`, `MCP_API_BASE` and
  `MCP_TOOL_BASE`. These are addresses, not credentials. All four now stay on
  the UI server.
- **The web UI's backend proxy takes no upstream address from the caller.** It
  forwarded any method and path to whichever configured address a request named
  in `X-Backend-Base`, so a configured MCP server's every route was reachable
  through the web UI (each route's own authentication still applied). The header
  now names one of two targets, and only the calls the web UI makes are
  forwarded: `mcp-tool` takes `GET /health` and `POST /call_tool`, `mcp-api`
  takes `POST /customers/register`. Anything else is refused. API calls send no
  such header. **Upgrading:** reload web UI tabs that were open during the
  upgrade (their calls are refused until then), and change any client of your
  own that sent a URL in `X-Backend-Base` to `/api/public/backend-proxy`.
- **Generic error replies.** The UI's backend proxy returns a fixed message
  instead of the underlying error text; the report-email function keeps the
  SMTP host, user and stack in its log and returns the stage and server reply
  only; the SMTP diagnose function returns the error message rather than the
  stringified error object.
- **Inference session id from a CSPRNG.** The UI's fallback for browsers
  without `crypto.randomUUID` used `Math.random`; it uses `getRandomValues`.
- **Subresource integrity on the developer guide's script.** The hand-written
  guide page loads highlight.js from a CDN; the tag now carries the published
  sha512, `crossorigin` and `referrerpolicy`.
- **LangChain and LangGraph move to 1.x, and cryptography to 50.** Every
  advisory against the 0.x LangChain/LangGraph pins is fixed only in a 1.x
  release, and the 0.x LangGraph line also held cryptography at 44.0.3.
  Reinstall the requirements (or pull the new images) to get them; code of your
  own that imports the 0.x APIs from this environment needs LangChain's 1.0
  migration. The openai SDK that comes with them sends through `httpx2`, so a
  proxy hook or test mock that patches only `httpx` no longer sees
  OpenAI-compatible model calls.
- **Dependencies.** The dependency set also moves ray 2.49.2 → 2.56.0, mlflow
  3.14.0 → 3.17.2, pyarrow 16.1.0 → 23.0.1, urllib3 1.26.20 → 2.8.0,
  fsspec/s3fs/gcsfs 2026.6.0, soupsieve 4.x (Python 3.11.5 and later) and
  dulwich 1.2.22. The advisory ids are in the dependency entries under
  [Unreleased] below. **The Ray cluster image and both Ray CRs now say
  2.56.0**; a cluster running the 2.49.2 image must be updated with the chart.
- **Still open, with no fixed release.** ChromaDB 1.5.9: two critical
  (GHSA-f4j7-r4q5-qw2c, GHSA-36p7-vc44-83pf) and two high
  (GHSA-2wm9-hf6c-p5cr, GHSA-xph7-9rjv-w5fr) advisories; the Helm chart runs a
  ChromaDB server by default, without authentication. The NetworkPolicy below
  limits who can reach it; it fixes none of them. See
  [SECURITY.md](SECURITY.md#chromadb-no-fixed-release) for what is affected and
  how to reduce the risk. On Python below 3.11.5, soupsieve stays on 2.x with its three ReDoS
  advisories. Ray's token authentication is off by default
  (GHSA-gx77-xgc2-4888); that is a deployment setting, not a version.

### Fixed

- **The connections health check passes on a default Helm install**, as does
  listing tables on a saved connection: the chart now tells the UI server where
  the MCP server is (`config.mcpServerUrl`, else its own MCP Service).
  Registering a database from the web UI stays off until you set
  `webui.mcp.apiBase`; the MCP server's `/customers/register` asks for no
  sign-in, so setting it lets anyone who can open the web UI call it. Without
  it the form now says the service is not configured.
- **Inference API snippets show an address that can be called.** The cURL and
  Python snippets showed the in-cluster API address.
- **Training on a shared KubeRay cluster runs.** RayJob manifest, RBAC, object
  storage access, checkpoint storage and the pods' namespace are corrected, and
  every per-job Ray template runs Ray 2.56.0. The details are under
  [Unreleased] below.

### Changed

- **The local provider's default model is Granite 4.0 3B; gpt-oss-20b is the
  quality option.** The default was a Qwen3 4B build and the vLLM default was
  Qwen2.5 14B; the install guide also listed `qwen2.5:3b-instruct`, a model under
  a non-commercial licence. `granite4:3b` (IBM, Apache-2.0; 2.1 GB on disk,
  about 5 GB of memory at the 32k context the manifests serve) is now the default
  in `app/core/inference.py`, the Helm chart, the Ollama manifest,
  `.env.example`, `NOTICE` and the docs. `gpt-oss:20b` (OpenAI, Apache-2.0;
  13 GB on disk, 12 to 13 GB resident) is the quality option: pull it separately
  and set `INFERENCE_LOCAL_MODEL_LARGE` and `INFERENCE_LOCAL_MODEL_SMALL` to it;
  the local provider then asks it for low reasoning effort, which answered a short
  question in 1.5 s and 81 tokens where the server's default took 4.3 s and 247.
  The GPU (vLLM) manifest serves gpt-oss-20b, labelled the quality option. No Qwen
  model is a default of the local provider any more; hosted-provider routing
  tables still name some Qwen models, and a model you set yourself is kept.
  **What changes for you:** a local setup that relied on the old default now
  asks the server for `granite4:3b`, so pull it first (2.1 GB) or set the model
  you want; a cluster that already pulled the old tag keeps serving it until its
  pod is re-created. The in-cluster model server is still off by default
  (`localLLM.enabled=false`); when you turn it on, the Ollama pod now requests
  8 Gi (limit 12 Gi) and 2 CPU (limit 8), up from 4 Gi and 500m, and sets
  `OLLAMA_CONTEXT_LENGTH=32768`; for gpt-oss:20b raise the memory to 16 Gi
  (limit 24 Gi). The speed and memory figures were measured through the local
  provider on an Apple-silicon Mac, not on CPU-only nodes or with vLLM
  (`deploy/inference/README.md`).
- **Ray clusters are capped, and unready ones are cleaned up.** Per-job Ray
  clusters (the opt-in `AVALOKA_ALLOW_LEGACY_RAY_CLUSTER=1` path) and per-user
  clusters (`RAY_PER_USER_CLUSTERS=1`) had no limits: one whose image tag no
  longer existed sat in `ImagePullBackOff` for 33 days. Now the worker floor is
  0 (`RAY_TRAINER_MIN_WORKERS`) with the autoscaler on; creation fails fast,
  naming the setting, when the configured image is not in its registry
  (`RAY_IMAGE_PREFLIGHT`, on by default; turn it off for an air-gapped
  install), and deletes the cluster if a pod cannot pull for 5 minutes or it is
  not Ready after 15; at most `RAY_MAX_CLUSTERS_PER_USER` (2) and
  `RAY_MAX_CLUSTERS_TOTAL` (6) per-job clusters exist, and a request past that
  is refused with an error that lists them; per-user clusters get a total cap
  (`RAY_USER_CLUSTER_MAX_TOTAL`, 20), and one that never became Ready and is
  unused is removed after 30 minutes. A Celery beat reaper deletes per-job
  clusters that are expired, older than 24 hours or stuck pulling, but **it only
  logs what it would delete** until you set `rayCost.legacyReaperDryRun=false`.
  All of it is under `rayCost:` in the chart; see `docs/operations.md`.
- **The chart sets resource requests on the bundled Supabase pods and lowers a
  few others.** Autopilot bills on requests, and a container with none is billed
  500m CPU and 2Gi. The Supabase gotrue, postgrest, storage, kong and
  email-templates containers had none and now have a small request and a limit.
  The Supabase database request goes **up** to 512Mi (it was killed for memory
  at 256Mi). ChromaDB, Postgres, MCP, the Celery executor and the Ray
  autoscaler sidecar come down to their measured use. The GKE overlay's 3Gi API
  request now carries a CPU request. Celery's memory request and limit are
  unchanged. **Upgrading:** single-replica components restart when the new
  requests are applied.
- **LangSmith tracing is set off in the chart.** The API, Celery, the
  scheduled-script executor, LangGraph and MCP pods get `LANGSMITH_TRACING=false`
  and `LANGCHAIN_TRACING_V2=false`, so a stray `LANGSMITH_API_KEY` cannot turn
  tracing on silently. `config.langsmithTracing=true` turns it on deliberately.
- **Upgrade the web UI image together with the chart.** The chart's
  `webui.image.tag` defaults to `main` with `pullPolicy: IfNotPresent`, so an
  upgrade can keep running the UI image a node already has, which still
  publishes the addresses above. Set `webui.image.tag=1.0.1`. `helm upgrade
  --reuse-values` keeps your old image values, so set it there too; it renders
  with a 1.0.0 release's values, taking the new MCP default and leaving
  `webui.publicApiBase` empty. An older UI image under the new chart behaves as
  before. The new image under an older chart reports the query service as not
  configured unless `webui.mcp.toolBase` is set.
- **New setting: `PUBLIC_API_BASE` (chart value `webui.publicApiBase`).** The
  API address your users' own scripts can reach. It is published into the page
  and used in the inference cURL and Python snippets. Unset, they show
  `<YOUR_API_URL>`.
- **ChromaDB is fenced and pinned.** The chart adds a NetworkPolicy that admits
  only the API and LangGraph pods to the ChromaDB server, and runs
  `chromadb/chroma:1.5.9` pinned by digest instead of `latest`. The policy
  works only where the network plugin enforces NetworkPolicy. **Upgrading:**
  anything else of yours that called this ChromaDB must be added to
  `chroma.extraIngressFrom`; `helm upgrade --reuse-values` keeps your old image
  (use `--reset-then-reuse-values` or set `chroma.image`). Once ChromaDB is
  Ready after the upgrade, restart the API and LangGraph Deployments if they
  logged `Failed to bootstrap ChromaDB`. The staging compose file runs the same
  image and binds port 8000 to 127.0.0.1; re-creating its container discards
  the data in it (it mounts `/chroma/chroma`, the server writes to `/data`).
- **Version surfaces.** `VERSION`, `pyproject.toml`, the Helm chart's `version`
  and `appVersion`, `avaloka --version` and `GET /version` all read 1.0.1,
  including `GET /version` when `AVALOKA_EDITION=oss` is set, which used to
  answer a fixed `1.0.0` whatever the file said.
- **Images.** The `v1.0.1` tag publishes the four images under
  `ghcr.io/guruvaidev/` tagged `1.0.1` and `1.0`.

### Removed

- **Milvus and `pymilvus`.** Neither is installed or deployed any more: the
  client, the chart's Milvus and etcd, the `milvus:` values and the root
  `docker-compose.yml` are gone. Layer 4 episodic memory is **off by default**
  (`MEMORY_L4_BACKEND=none`, chart `memory.l4Backend`). To keep it, opt in to
  `pgvector`; with the chart, `--set memory.l4Backend=pgvector` runs a separate
  Postgres for it. **Data in an existing Milvus is no longer read**, and nothing
  migrates it automatically; `docs/upgrade-l4-pgvector.md` has an export and
  re-embed recipe, which has not been run against a live Milvus. The renamed
  settings are listed under [Unreleased] below.
- **`dvc` is no longer installed.** Nothing in `app/`, `avaloka/` or the images
  imports or runs it. It was the only parent of `pygit2` (GPL-2.0 with a linking
  exception), `grandalf` (GPL-2.0 or EPL-1.0), `asyncssh` (EPL-2.0 or GPL),
  `dulwich`, `diskcache` and about two dozen smaller packages, so the API,
  LangGraph and inference-service images lose them too. That also closes the
  `diskcache` advisory GHSA-w8v5-vhqr-4h9v, because the package no longer ships.
  A program you install yourself (`pip install dvc`) is unaffected.

### Licences

- **`THIRD_PARTY_LICENSES.md` is new.** It lists the dependencies that are not
  plainly permissive and why each is accepted (three LGPL libraries used
  unmodified and replaceable, MPL-2.0 packages, packages that ship a NOTICE),
  and two things that are **not** accepted but that an install can still resolve:
  `langgraph-api` and `langgraph-runtime-inmem` (Elastic-2.0, source-available,
  not open source), which the LangGraph server dependency still resolves in this
  release, and the NVIDIA CUDA wheels that the default PyPI `torch` brings in on
  Linux. The file says which images are affected. This release removes neither.

### Compressed or binary files sent as CSV

- **Fixed: compressed or binary content under a `.csv` or `.tsv` name.** The
  command line, `POST /api/upload` and `POST /api/register-existing-storage`
  read such files as text, so the result depended on the bytes: a refusal, a
  table of unreadable characters, a 500, or a crash of the file reader. They
  are now refused with a message saying what the file holds. A crash of the
  reader on upload or registration is answered with 422 and leaves nothing
  behind. Compressed files under their own names (`.csv.gz`, `.tsv.gz`) still
  load on the command line, with the delimiter read from the decompressed text.
- **Changed behaviour.** Content recognised as compressed or binary is refused,
  with 422 on the API, including some that used to load: UTF-16 without a
  byte-order mark, UTF-32, and files that use a control character such as SOH
  as the delimiter. Text dense in control characters is refused too: CP437
  glyph bytes, mainframe shift-out/shift-in bytes, rows framed with STX and
  ETX, and rows made mostly of NUL markers. Re-export these as UTF-8 without
  the control characters. A UTF-16 file that has a byte-order mark and decodes
  as UTF-16 is treated as before.
- **What is checked.** A heuristic over the first 64 KiB (container
  signatures and the share of control bytes, plus the end of the file for
  Parquet and ORC). It does not prove that a file is text: binary data further
  in, raw compression blocks with no signature and some very short compressed
  files still get through. `POST /api/register-existing-folder` and analysis
  code that reads a CSV itself are not covered. A registered file that passes
  the check and still cannot be read is answered with 422 and nothing is kept.
