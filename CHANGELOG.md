# Changelog

All notable changes to Avaloka are documented here. The format is based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project aims to
follow [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

Changes land here first and move under a version heading when that version
is cut. Nothing is waiting here at the moment.

## [2.0.0] — 2026-12-25

This entry holds everything since the 2.0 pre-release notes below, and the 2.0.0
line carries those notes too.

### Added

- **Instant Analysis answers.** `POST /api/instant` takes one question about one
  of your uploads and returns a run: a checked report, one question back, or a
  plain-words refusal; `GET /api/instant/{run_id}` and its `/export.html`,
  `/report.md` and `/notebook.ipynb` serve it. The **Ask** page and the report
  page use it. A recipe is chosen by fixed rules; a model is asked only when the
  rules are unsure and only when the inference provider runs on the
  deployment's own hardware, and it sees the question and column names, never
  a row. Every figure is computed by code. Runs are stored per user in the
  blob store the uploads use (a local directory, `AVALOKA_INSTANT_DIR`, only in a
  single-process development install). On a sampled file, totals are scaled up
  from the sample and marked as estimates; a question asking for an average gets
  a mean. `duckdb` is now in
  `requirements.txt`. Not included: saved reports, share links, payment, and
  hand-off of an unmatched question to the code-writing agents.

### Changed

- **A default install runs no LangGraph server.** The API keeps the thread registry
  itself, in Redis, and `langgraph.enabled` is now `false` in the chart. Set
  `LANGGRAPH_API_URL` (chart: `langgraph.enabled=true` or `langgraph.externalUrl`) to
  keep using a server. Threads listed by a server you turn off are not copied over;
  their conversations stay in Redis. `LANGGRAPH_API_URL` now defaults to empty.
- `.env.bak*` files are kept out of the Docker build context.

### Changed

- **Ray jobs run on the Avaloka Ray image.** `avaloka-ray` now contains the `avaloka`
  package and the libraries its loaders need (CSV, Parquet, JSON, PDF, image,
  directories). Video is not included (its decoder, FFmpeg, is LGPL) and a video
  dataset is told so. RayJobs and per-user RayClusters use it by default and honour
  `AVALOKA_RAY_IMAGE` (chart: `ray.image`), and install nothing at job start. A cluster
  that runs a stock Ray image no longer gets those libraries installed for it.

### Added

- **Deterministic data-quality guards in the data agent.** A flag that the data cannot
  support an answer no longer depends on the model. `avaloka.data_agent.quality` computes,
  once per source and without a model, facts about the data (missing share, row and group
  counts, constant columns, exact duplicate rows and repeated keys, pairwise correlation)
  and, for the question asked, eight checks: missing data, small sample, constant column,
  duplicates, forecast horizon too long for the history, collinear predictors, a named
  column that is absent, and a causal question with no stated design. Findings reach the
  model as a mandatory observation before its first call; an answer that states a number
  while ignoring a relevant finding fails review with the sentence to add, and if the model
  still omits it the mission places that sentence itself. Thresholds are one `QualityConfig`;
  `MissionPolicy.data_quality_guard` turns it off; a request without
  `DataMissionRequest.quality` behaves as before.

### Fixed

- **Instant Analysis reads more ways of asking.** "Not the trend, just the total"
  no longer runs a trend, "versus a year ago" compares with last year rather
  than the period before, a request to write something is not analysed, common
  misspellings of analysis words are understood, and more everyday phrasings
  are recognised. Two new sets of harder questions measure it
  (`tests/recipes/intent_questions/`).
- **`avaloka train` works when a text column has missing values.** The Data
  Engineer trims whitespace through pandas' nullable `string` dtype, which marks
  a missing value as `<NA>`; scikit-learn's imputer found missing values with
  `X != X`, and `pd.NA` refuses to be a boolean, so training stopped with
  "boolean value of NA is ambiguous" on any dataset with a missing text value
  (Kaggle Titanic, the UCI diabetes readmission data). The preprocessing pipeline
  now converts `<NA>` to `np.nan` before imputing, so it also holds when a fitted
  pipeline predicts on such rows. This was defect F1 in `docs/TEST_PLAN-CLI.md`
  (`avaloka/modeling.py`, `tests/avaloka/test_modeling_missing_text_features.py`).
- **A grouped goal that cannot be answered as asked now says so.** "Revenue per
  units by region" returned total revenue, and "by region and product" grouped by
  region only, neither saying anything was left out. Both now report that no
  comparison was calculated and why. A column named in a filter, as in "by region
  where channel is w", is not treated as a second group.
- **A data transfer no longer writes without a readable review or after a failed check.** A
  reviewer call that failed, a reply that could not be read, or a verdict given as text used
  to count as approval, and a repaired transform that failed the syntax or schema check could
  still run. The review is now asked once more and then the transfer is refused;
  `AVALOKA_STRICT_LOGIC_VALIDATION=0` proceeds with a warning instead.

- **A plain model reply is no longer a way around the data agent's review.** A reply with no
  tool call ended the mission as `content_answer` and skipped the review gate, which small
  local models do in roughly half their runs. A reply that states figures or a table now gets
  the tool-answer review (shape, grounded refusal, data-quality caution) plus a deterministic
  check that every figure it states appears in a tool result of the run, the question, or
  the schema/profile facts (thousands separators, `%`, `k`/`million` and rounding to the
  stated precision are normalised; nothing is derived). One repair is offered; if it still
  fails the mission ends `review_failed` with no answer and a plain
  `verification_statement` ("Could not verify this answer against the data ..."). Greetings,
  thanks, clarifying and capability questions are not touched and cost no model call.
  `MissionPolicy.review_content_answers` turns it off.

- **The data agent's review gate no longer fails a correct, grounded refusal.**
  A question that asks for a number required a digit in the answer, so "There is no
  revenue column in this table." ended `review_failed` and graded as unanswered. A
  digit-free answer now passes only when it is a refusal that checks out against the
  source's own schema (`DataMissionRequest.schema`): a named column or table that is
  absent (case, spaces, underscores and a plural s ignored, nothing fuzzier), or a
  stated row or group count that matches. Deterministic, no model call. A refusal
  naming a column that exists, one whose claim cannot be checked, and any other
  digit-free answer still fail review, and a request without a schema behaves as
  before. The harness that builds the request must pass the schema for the new path
  to apply.
- **Ask page and Instant Analysis.** A CSV that is not UTF-8 is analysed instead of
  failing with a server error, and the text `nan` in a CSV is read as a missing value.
  A headline that asks which group is highest or lowest now names it when there is a
  single plain-text answer. Two requests joined by "and" are treated as two questions.
  A refusal made before any analysis was chosen is titled "Your question", a run that
  cannot be read says so, a server error shows its status, and "Try Deep
  Investigation" carries the question into the chat box without sending it. The sample
  that was too small to answer its own suggested questions is no longer offered.
- **Grouped results keep their group names.** An average by region now says which
  region each figure belongs to, in the chat reply and in the saved result.
- **Cut results say so.** A Ray job's result that keeps only the first 1,000 rows now
  states the real count. The database query tool returns `truncated` and `total_rows`
  (the total is unknown for a cut SQL result). A Ray script that only prints keeps its
  printed output in the artifact and the reply.
- **Data agent loop limits and benchmark runner.** The data agent's error and
  repeated-call budgets now reset after progress, and a failing call repeated after it
  has changed strategy still ends the run. In the data-agent benchmark runner, code
  runs as the model wrote it (backslashes are no longer interpreted first), output
  without the result marker is kept, a large result is bound as data with its size
  stated, and a MongoDB query without a limit returns up to 10,000 documents rather
  than five.
- **Scheduled analysis results are shown** on the analysis page, and wide result tables
  are no longer clipped.
- **Web app.** No Ray dashboard button where there is no dashboard; no placeholder
  dataset chip before anything is uploaded; the headings in Auto Insights no longer
  wrap one letter per line on a narrow screen; and a local sign-in no longer makes
  account calls that can only fail.

### Changed

- **Sessions with only local models** and two or more datasets also give the planner
  each file's column names, types and sample size. Nothing derived from the values is
  added, and nothing is added when any model is hosted. `AVALOKA_SOURCE_PROFILE=0`
  turns it off.
- **The quickstart's local model is `granite4:3b` (2.1 GB), not `gemma4:e4b`
  (9.6 GB).** `scripts/quickstart.sh`, `docker-compose.quickstart.yml`, the
  README, the install guide and the demo guide all name it. It is Apache-2.0,
  tool-capable and already the product's default local model. The planner now
  vetoes the training route for English analysis requests that name a column,
  because `granite4:3b` over-routes them; the rule is fitted to a test set and
  has not been re-checked on a running quickstart.

- **Forward merge of the 1.6.2 line.** Brings over what 1.6.2 carried that this
  line lacked: the cost-guard Cloud Function (`deploy/gcp/cost-guard`, withheld
  from the public tree); Ray per-job and per-user cluster cost controls
  (`rayCost:` in the chart, image pre-flight, reaper); chart resource requests
  sized to measured use and LangSmith tracing pinned off; a NetworkPolicy and a
  pinned image for the Chroma server; `dvc` dropped from the requirements;
  `THIRD_PARTY_LICENSES.md`; and the rest of the usage-beacon switches
  (`RAY_USAGE_STATS_REPORT_URL`, the same defaults in the `avaloka` CLI package,
  `thirdPartyTelemetryEnv` in the chart, a `.env` opt-in is kept).

- **The local provider's default model is Granite 4.0 3B; gpt-oss-20b is the
  quality option.** The default was a Qwen3 4B build; the vLLM default was
  Qwen2.5 14B. Now `granite4:3b` (IBM, Apache-2.0; 2.1 GB on
  disk, about 5 GB resident at the 32k context served, tool calling) is the
  default in `app/core/inference.py`, the Helm chart, the Ollama manifest,
  `.env.example`, `NOTICE`, the benchmark's model preference, the laptop-profile
  fallback and the docs. `gpt-oss:20b` (OpenAI, Apache-2.0; 13 GB on disk,
  12 to 13 GB resident) is the quality option: pull it separately and set
  `INFERENCE_LOCAL_MODEL_LARGE` / `_SMALL` to it. The local provider now sends
  `reasoning_effort="low"` to a gpt-oss tag (it used to go unsent because only
  the hosted id `openai/gpt-oss-...` matched; a short answer took 1.5 s and 81
  tokens at low against 4.3 s and 247 at the server's medium default), and
  never to a model that does not take it. The Ollama pod asks for 8 Gi
  (limit 12 Gi), sized for Granite; for gpt-oss:20b raise it to 16 Gi / 24 Gi.
  It also sets `OLLAMA_CONTEXT_LENGTH=32768`, because Ollama sizes its cache to
  the context and the model allows 128k (Granite: 2.5 GB at 4k, 5 GB at 32k,
  13 GB at 128k). The vLLM GPU manifest keeps gpt-oss-20b, labelled the quality
  option, and so does the cluster alternate `AVALOKA_LOCAL_MODEL_CLUSTER_ALT`
  (`openai/gpt-oss-20b`); no vLLM tool-call parser for Granite 4.0 is verified.
  A cluster that already pulled an earlier tag keeps serving it until the pod is
  re-created. Measured through the local provider on an Apple-silicon Mac, not
  on CPU-only nodes or vLLM; see `deploy/inference/README.md`. No Qwen model is
  a default of the local provider.

- **PDF OCR rendering uses pypdfium2 instead of PyMuPDF.** PyMuPDF is licensed
  AGPL-3.0; pypdfium2 is Apache-2.0 or BSD-3-Clause and bundles PDFium
  (BSD-3-Clause). The `documents` and `complex` extras now install `pypdfium2`.
  Pages are still rendered at 150 DPI for OCR, text extraction is still `pypdf`,
  and the oversized-page limit is now checked before the page is rendered. A
  test rejects PyMuPDF in any dependency manifest.

### Security

- **A local model never gets a cloud backup.** With a local provider
  (`local`, `vllm`, `ollama`, `kind`, globally, per role or per agent), a model
  name OpenRouter also knows, such as `openai/gpt-oss-20b`, got an OpenRouter
  backup when `OPENROUTER_API_KEY` was set. The model training agent asks its
  backups itself when a reply holds no tool call, so a local model that answered
  in prose had that conversation sent to OpenRouter. Elsewhere the backup
  answered only to a raw transport `OSError`; HTTP errors, refused connections
  and timeouts from the local server did not set it off in our tests. No backup
  is attached now, nor for `INFERENCE_PROVIDER=openai` on a loopback or private
  base URL. Cloud roles keep their backup. The local provider also no longer
  takes a hosted API's address from `OPENAI_API_BASE`, and the CLI keeps a local
  choice (`INFERENCE_PROVIDER=local`, or `--llm-provider local` for the managed
  run's summary) instead of auto-selecting a hosted provider whose key is set.
  On an older build, set `AVALOKA_DISABLE_MODEL_FALLBACK=1`.
- **The agent stack is on LangChain/LangGraph 1.x, and cryptography is past 44.**
  Every advisory against the 0.x pins is fixed only in a 1.x release: langchain
  1.3.9 and langchain-anthropic 1.4.6 (file-search path traversal
  GHSA-gr75-jv2w-4656), langchain-core 1.2.22 (legacy `load_prompt` traversal
  GHSA-qh6h-p6c9-ff54; `image_url` token-counting SSRF GHSA-2g6r-c272-w58r),
  langgraph 1.0.10 (unsafe msgpack in checkpoint loading GHSA-g48c-2wqr-h844),
  langgraph-checkpoint 4.1.1 (two deserialization advisories), langgraph-sdk
  0.4.4 (URL path construction; `actions=` ignored on custom auth),
  langgraph-api 0.15.0 (relative webhook SSRF, assistant authorization,
  custom-auth Store scoping) and langchain-openai 1.1.14 (token-counting SSRF
  bypass). The 0.x langgraph line was also what held cryptography at 44.0.3
  with five open advisories: langgraph 0.6 caps langgraph-sdk `<0.3`, which
  admits only langgraph-api 0.5.x, which caps cryptography `<45`. With
  langgraph 1.x the resolver reaches langgraph-api 0.17, which itself requires
  cryptography>=50; the pin is now `>=50.0.0` (first release past
  GHSA-537c-gmf6-5ccf, GHSA-m959-cc7f-wv43, GHSA-m2h6-j472-rp4c,
  GHSA-jwv3-5hgf-82ww, GHSA-r6ph-v2qm-q3c2 and GHSA-g6cj-pr64-35w5). The same
  move lets packaging reach 26.x, so virtualenv (transitive, via dvc) takes its
  twelve fixes at 21.14.10. On this branch the server split
  (`requirements-langgraph-server.txt`) already kept the cap off the API
  image; the floor there moves from 42 to 50 as well, and `langgraph-api` is
  floored in the server file. The graph code did not change: the graph, checkpointer, message
  classes and provider clients this tree uses are unchanged in 1.x (LangChain's
  migration guides list only `create_react_agent` and the `langchain-classic`
  moves as breaking). Two things did change underneath: the openai SDK 3.x that
  langchain-openai 1.x pulls sends through `httpx2`, and langchain-openai
  re-raises the SDK's errors as subclasses of its own -- so an OpenRouter outage
  still failed over to the next tier but was recorded as "<model> could not
  answer" instead of "openrouter could not be reached". `app/core/model_tiers.py`
  now matches transport errors through the class hierarchy
  (`tests/test_model_tiers_transport_subclass.py`), and the routing test's
  network mock intercepts `httpx2` as well as `httpx`. `tests/test_langgraph_1x_security_pins.py` holds both requirement files and
  the installed set at or past each fixed release.

- **A web UI image older than the chart no longer learns the MCP address.** The
  chart now passes its default in `MCP_TOOL_BASE_DEFAULT`, which only a current
  UI image reads; `MCP_TOOL_BASE` is set only when `webui.mcp.toolBase` is.

- **The agent stack is on LangChain/LangGraph 1.x, and cryptography is past 44.**
  Every advisory against the 0.x pins is fixed only in a 1.x release: langchain
  1.3.9 and langchain-anthropic 1.4.6 (file-search path traversal
  GHSA-gr75-jv2w-4656), langchain-core 1.2.22 (legacy `load_prompt` traversal
  GHSA-qh6h-p6c9-ff54; `image_url` token-counting SSRF GHSA-2g6r-c272-w58r),
  langgraph 1.0.10 (unsafe msgpack in checkpoint loading GHSA-g48c-2wqr-h844),
  langgraph-checkpoint 4.1.1 (two deserialization advisories), langgraph-sdk
  0.4.4 (URL path construction; `actions=` ignored on custom auth),
  langgraph-api 0.15.0 (relative webhook SSRF, assistant authorization,
  custom-auth Store scoping) and langchain-openai 1.1.14 (token-counting SSRF
  bypass). The 0.x langgraph line was also what held cryptography at 44.0.3
  with five open advisories: langgraph 0.6 caps langgraph-sdk `<0.3`, which
  admits only langgraph-api 0.5.x, which caps cryptography `<45`. With
  langgraph 1.x the resolver reaches langgraph-api 0.17, which itself requires
  cryptography>=50; the pin is now `>=50.0.0` (first release past
  GHSA-537c-gmf6-5ccf, GHSA-m959-cc7f-wv43, GHSA-m2h6-j472-rp4c,
  GHSA-jwv3-5hgf-82ww, GHSA-r6ph-v2qm-q3c2 and GHSA-g6cj-pr64-35w5). The same
  move lets packaging reach 26.x, so virtualenv (transitive, via dvc) takes its
  twelve fixes at 21.14.10. On this branch the server split
  (`requirements-langgraph-server.txt`) already kept the cap off the API
  image; the floor there moves from 42 to 50 as well, and `langgraph-api` is
  floored in the server file. The graph code did not change: the graph, checkpointer, message
  classes and provider clients this tree uses are unchanged in 1.x (LangChain's
  migration guides list only `create_react_agent` and the `langchain-classic`
  moves as breaking). Two things did change underneath: the openai SDK 3.x that
  langchain-openai 1.x pulls sends through `httpx2`, and langchain-openai
  re-raises the SDK's errors as subclasses of its own -- so an OpenRouter outage
  still failed over to the next tier but was recorded as "<model> could not
  answer" instead of "openrouter could not be reached". `app/core/model_tiers.py`
  now matches transport errors through the class hierarchy
  (`tests/test_model_tiers_transport_subclass.py`), and the routing test's
  network mock intercepts `httpx2` as well as `httpx`. `tests/test_langgraph_1x_security_pins.py` holds both requirement files and
  the installed set at or past each fixed release.

- **Copying `.env.example` no longer turns LangSmith tracing on.** The file
  carried a non-empty placeholder `LANGSMITH_API_KEY`, and the LangGraph server
  traces for any non-empty value, sending each run's input to
  api.smith.langchain.com. The line is empty now. **If you copied the file
  earlier,** empty `LANGSMITH_API_KEY` in your `.env`, or set
  `LANGSMITH_TRACING=false`, unless you want traces.

- **A web UI image older than the chart no longer learns the MCP address.** The
  chart now passes its default in `MCP_TOOL_BASE_DEFAULT`, which only a current
  UI image reads; `MCP_TOOL_BASE` is set only when `webui.mcp.toolBase` is.

- **The agent stack is on LangChain/LangGraph 1.x, and cryptography is past 44.**
  Every advisory against the 0.x pins is fixed only in a 1.x release: langchain
  1.3.9 and langchain-anthropic 1.4.6 (file-search path traversal
  GHSA-gr75-jv2w-4656), langchain-core 1.2.22 (legacy `load_prompt` traversal
  GHSA-qh6h-p6c9-ff54; `image_url` token-counting SSRF GHSA-2g6r-c272-w58r),
  langgraph 1.0.10 (unsafe msgpack in checkpoint loading GHSA-g48c-2wqr-h844),
  langgraph-checkpoint 4.1.1 (two deserialization advisories), langgraph-sdk
  0.4.4 (URL path construction; `actions=` ignored on custom auth),
  langgraph-api 0.15.0 (relative webhook SSRF, assistant authorization,
  custom-auth Store scoping) and langchain-openai 1.1.14 (token-counting SSRF
  bypass). The 0.x langgraph line was also what held cryptography at 44.0.3
  with five open advisories: langgraph 0.6 caps langgraph-sdk `<0.3`, which
  admits only langgraph-api 0.5.x, which caps cryptography `<45`. With
  langgraph 1.x the resolver reaches langgraph-api 0.17, which itself requires
  cryptography>=50; the pin is now `>=50.0.0` (first release past
  GHSA-537c-gmf6-5ccf, GHSA-m959-cc7f-wv43, GHSA-m2h6-j472-rp4c,
  GHSA-jwv3-5hgf-82ww, GHSA-r6ph-v2qm-q3c2 and GHSA-g6cj-pr64-35w5). The same
  move lets packaging reach 26.x, so virtualenv (transitive, via dvc) takes its
  twelve fixes at 21.14.10. On this branch the server split
  (`requirements-langgraph-server.txt`) already kept the cap off the API
  image; the floor there moves from 42 to 50 as well, and `langgraph-api` is
  floored in the server file. The graph code did not change: the graph, checkpointer, message
  classes and provider clients this tree uses are unchanged in 1.x (LangChain's
  migration guides list only `create_react_agent` and the `langchain-classic`
  moves as breaking). Two things did change underneath: the openai SDK 3.x that
  langchain-openai 1.x pulls sends through `httpx2`, and langchain-openai
  re-raises the SDK's errors as subclasses of its own -- so an OpenRouter outage
  still failed over to the next tier but was recorded as "<model> could not
  answer" instead of "openrouter could not be reached". `app/core/model_tiers.py`
  now matches transport errors through the class hierarchy
  (`tests/test_model_tiers_transport_subclass.py`), and the routing test's
  network mock intercepts `httpx2` as well as `httpx`. `tests/test_langgraph_1x_security_pins.py` holds both requirement files and
  the installed set at or past each fixed release.

### Changed
- **`forecast_with_intervals` no longer optimises its Holt-Winters fit.** It uses
  heuristic initial states and fixed smoothing weights (0.2, 0.05, 0.1); estimating
  17 parameters on about 50 points gave a different interval width on different
  platforms. Its golden compares the width and the mean backtest residual with ranges
  of at most 0.01% either side, and `statsmodels` is pinned to 0.15.0.

### Added
- **Connector reads feed the catalog and the graph** (`app/connectors/registry.py`;
  design part B §B.5, the catalog half of 15b). `record_read` turns a
  connector's `ReadReceipt` into the owner's catalog registration (the
  receipt's columns, row count -- a floor when the read was truncated -- and
  source version, so a re-read of an unchanged source writes no version and
  the analysis pins the version it read) and into a `LOADED_FROM` lineage edge
  carrying the source-version and query digests, never the query text or a
  credential. Connectors say where a dataset lives with `locator_for()`
  (file name and format; backend, schema and table); `try_record_read` is the
  never-raising shape for agent paths; `read_and_record` does both.
- **Object stores on the connector contract** (`avaloka/connectors/objectstore.py`;
  design part B, 15c). S3, GCS and Azure (and the local and in-memory
  filesystems the tests use) are one `ObjectStoreConnector`: a bucket and an
  optional prefix, read/schema/sample, no push-down, no data sockets beyond
  the one host `endpoints()` names (a GCS service account's token exchange
  also reaches Google's OAuth endpoint, and options that name no key leave the
  backend's default credential lookup in charge). Options (keys, service account, SAS, endpoint)
  arrive only as a sealed `Credentials` document; a signed URL or userinfo in
  the store URL is refused as a credential. `source_version()` is the object's
  ETag (size and mtime where there is none) and over a prefix the set of them.
  The conformance suite now runs on an in-memory store, a local directory and
  S3 against an in-process moto server, where the socket recorder sees a real
  socket.
- **Cloud keys are sealed, never plaintext** (D15.3). Migration
  `20261116130000` drops the plaintext branch of `cloud_datasets`'
  credentials CHECK (`NOT VALID`, so rows written earlier survive until
  sealed), retires the anon-callable `encrypt_cloud_credentials` RPC, and the
  backend seals: `POST /api/cloud-connections` is now the one place a key
  enters the table (AES-GCM under `DB_ENCRYPTION_KEY`, in process), both UI
  writers post there instead of inserting keys themselves, and rows written
  before the migration are sealed at API start-up (`seal_plaintext_rows`,
  also `python -m app.api.cloud_connections seal`). An opened row becomes one
  `Credentials` document for the connector (`object_store_connector`).
- **The connector contract, extended** (`avaloka/connectors`; design
  `docs/design/1.7-DATA-PLATFORM.md` part B, 15a). Every connector declares
  its `Capability` set (read, pushdown, write, schema, sample, stream) and a
  method it did not declare refuses the call. `endpoints()` lists every
  host:port it will open; `source_version()` is stable for an unchanged source
  and moves when it changes; `read()` and `sample()` return bounded Arrow
  results with a `ReadReceipt` (rows, bytes, `truncated`, what stopped it, the
  sample method, a query digest and never the query text). A sample returns
  min(n, rows): a Postgres `tablesample` that comes back short (block
  sampling can miss every page of a small table) is re-drawn by `random`, and
  the receipt names `random`. A push-down is
  parsed with sqlglot in the connector's dialect and refused unless it is one
  parameterised SELECT over one table made of the plan's node types
  (`avaloka/connectors/sqlguard.py`). A local-file connector (CSV, Parquet)
  joins the registry. The conformance suite
  (`tests/avaloka/connector_conformance.py`) is parametrised from the
  registry: sqlite and files natively, Postgres in the containers lane.
  `read(query)` now returns a `ReadResult`; call `.to_pandas()` for the frame.
- **The catalog on the command line, and `/datasets` over the catalog**
  (16g). `avaloka catalog list|show|use|forget` works on a local SQLite
  catalog under `~/.avaloka` (SQLAlchemy from the `sources` extra, imported
  only when used) or, with `--server`/`--token` (env `AVALOKA_API_URL`,
  `AVALOKA_API_TOKEN`), on a hosted catalog through `/catalog/datasets` over
  plain urllib -- the CLI gains no dependency and still never imports the
  application. `avaloka analyze` registers the file it reads (columns, a
  content hash) and accepts `my.<name>`, `my.<name>@<version>` or
  `analysis:<id>` in place of a path. `GET /datasets` now answers with the
  session store's datasets plus the catalog's file and derived datasets the
  sessions no longer hold; Redis-only datasets are kept. The catalog store
  itself moved to `avaloka/catalog/store.py` (no `app` imports);
  `app/catalog/store.py` wraps it with the lineage graph and keeps every name.
- **The catalog in chat** (`app/catalog/chat.py`; design part C §C.6, 16f).
  `find_datasets` searches the caller's own catalog (names, tags, terms, the
  analyses that used a dataset) and answers with each dataset's `my.<name>`
  handle and a code-written summary; `use_dataset` resolves `my.<name>`,
  `my.<name>@<version>` or `analysis:<id>` to one (dataset, version) and binds
  it to the turn exactly like a fresh upload (`active_dataset_id`,
  `datasets_context`, `uploaded_csv_columns` from the catalog's schema, the
  file from the session store), pinning the version a past analysis read when
  asked for it. A dataset whose copy Avaloka no longer holds is named and not
  bound. The planner advertises both tools, answers a bare "use my.<name>" or
  "my datasets" without a model, and never lets generate_code answer either.
- **The dataset catalog, personal** (`app/catalog`, `/catalog/datasets`;
  design `docs/design/1.7-DATA-PLATFORM.md` part C). Every dataset an
  analysis touches -- an upload, a table read through a connection, the
  output an analysis produced -- is registered to its owner with its typed
  columns, and a new version is written only when the schema fingerprint or
  the source's own version marker changes. Each analysis pins the version it
  used, so `my.<name>`, `my.<name>@3` and `analysis:<id>` resolve to one
  `(dataset, version)` for the planner. `DELETE` removes versions, terms and
  the lineage nodes, column digests and vault rows (`LineageStore.forget`),
  leaves a nameless tombstone, lists derived datasets rather than deleting
  them, and says which copies it did not reach. Locators carry names and ids
  only; a key or value that looks like a credential is refused. Catalog
  events carry kind, outcome and size buckets, never a name. Two capability
  flags: `dataset_catalog` (open, every edition) and `shared_catalog`
  (Enterprise; `POST .../share` answers 403 with the edition sentence
  elsewhere). The hosted migration adds owner-only row-level security and a
  trigger that refuses any visibility but `personal` outside Enterprise.
- **The Analysis Recipe Library** (`avaloka/recipes`): `profile`, `describe`
  and `trend` run as DuckDB SQL plus pandas statistics with no model in the
  loop, and each emits a verified Outcome Report and a parameterised
  notebook; golden and mutation tests under `tests/recipes` pin every figure.
  DuckDB, scipy and statsmodels are the `avaloka[recipes]` extra.
  - `compare_periods`, `segment`, `correlate`, `regress` and `anomalies`
    join the library: two-window comparison with a bridge by dimension,
    share and concentration by group, correlation with a within-group
    (Simpson) check, OLS with HC3 errors and VIF, and robust-z anomalies on
    the seasonal residual. Each ships goldens for its misleading-data cases
    (incomplete latest period, high-cardinality dimension, Simpson's paradox,
    leakage, collinearity, too many points flagged) and a mutation test.
  - `cohort_retention` and `ab_test` complete the ten: the cohort × period
    matrix with a size-weighted retention curve (an unfinished latest period
    left out), and the two-proportion z / Welch t comparison of experiment
    arms with intervals, power at the observed rows and the sample-ratio
    check that refuses a mis-split experiment. `ab_test` is the one recipe
    whose wording may say "effect", and only after that check passes; the
    gate vocabulary gains `min_cohorts` and `power`.
  - Every recipe's notebook now ends with an `evidence` cell that prints the
    report's cited evidence leaves as JSON, and the parity test
    (`tests/recipes/test_notebook_parity.py`) executes each reported golden's
    notebook in a fresh kernel through `avaloka.recipes.notebook_exec` and
    proves it reproduces the report's figures; nbclient, nbformat and
    ipykernel are the `avaloka[recipes-test]` extra.
  - **Outcome Report schema 1.1**: three optional fields a 1.0 reader
    ignores — `data_checks[]` (the recipe's quality gates, each with its
    verdict and its deciding number as a verified figure), `provenance.recipe`
    and `provenance.engine` (duckdb, scipy, statsmodels, pandas versions). The
    HTML and Markdown exports render them as an **Evidence** / "Source-data
    checks" section and footer lines; a 1.0 document renders as before. Every
    recipe report now carries them, and `build_report` raises on a headline,
    bullet or method template over its slot's limit instead of cutting it.
  - **Bounded execution** (`avaloka/recipes/budget.py`): every recipe run
    has a `Budget` it cannot exceed — rows and bytes (the ONLINE lane's
    100k rows / 50 MB; `AVALOKA_RECIPE_*` overrides), DuckDB `memory_limit`
    and `threads`, and a wall clock. A larger source is analysed on a
    deterministic reservoir sample and the report says so (`sampling`
    caveat, `method.sample` with the real counts); past the sampled lane's
    ceiling the run refuses `too_large` (new in `REASONS`); past its clock
    it refuses `engine_timeout` — in plain words, never a traceback.
    A sampled run is `qualified`, and the notebook it ships takes the same
    sample (`SAMPLE_ROWS` / `SAMPLE_SEED` in its `parameters` cell, the
    engine's own statement in its load cell), so it still reproduces the
    report. `RunResult.budget_report` records what was spent; `load_and_run`
    no longer reads the whole file into pandas. A `heavy` test proves a
    5,000,000-row file ends `qualified sampling` within the budget.
- **Intent parsing for Instant Analysis** (`avaloka.recipes.intent`): a
  recognizer that checks a model's JSON against the closed recipe
  vocabularies and never coerces, a deterministic heuristic parser with a
  causal-question flag, and a generic binder that returns one Ask or a named
  Refusal; `intent_model` retries a rejected reply once with the reason. 129
  golden questions and the no-spend `instant_intent` benchmark track score it.
- **The conversational probes now measure the product.** A new
  `conversational_product` benchmark family drives the eleven probes through the
  compiled agent graph and grades the reply a user would see. It replays a
  committed recording (gpt-oss through OpenRouter, the router's defaults) by
  default, so it needs no model and no network, and `--live` runs it on a real
  model (local first, then Groq, never Anthropic). Where the application is not installed it reports SKIP. CI runs the
  replay in the Python test step.
- `/instant` ("Ask" in the rail): the Instant Analysis landing surface — drop a
  CSV/XLSX/XLS or pick one of three sample datasets, see the upload's data
  profile (rows, columns, per-column type / missing / distinct, quality
  concerns from `GET /api/datasets/{id}/profile`), then ask one question. The
  question is posted to `POST /api/instant` (see the Instant Analysis entry
  under 2.0.0).
- `/instant/:runId`: the report page a question lands on. The run's verified
  HTML export renders inside `<iframe sandbox="allow-scripts">` (one
  renderer, sized by the export's own height message); an Evidence panel
  lists each source-data check by label and status word with the report's
  caveat sentence, and carries no number; a Limitations panel shows the
  caveats, what did not verify and the method summary as the report wrote
  them; downloads for the `.html` and `.ipynb` (and `.md` when present); a
  question-back renders its options as chips that ask again; a refusal points
  at Deep Investigation. Share is disabled until saved reports (PR-13) and the
  paywall card reads its copy from one config object with no price (PR-8).
### Changed

- **Container images are GPU-free by default.** Every Avaloka Dockerfile now
  builds without NVIDIA or CUDA packages (the API image no longer carries
  `nvidia-nccl-cu12`, the Ray images no longer list `cupy-cuda12x`), and the
  build fails if one appears. `--build-arg ACCELERATOR=gpu` builds the CUDA
  variant. The CI environment installs `xgboost-cpu` for the same reason.
  **If you run `modelServer.gpu.enabled=true`**, set `modelServer.gpu.image` to
  a GPU build: with a CPU-only image that server now exits at start and says so,
  and a training or batch-inference job with `use_gpu` on a CPU-only image fails
  at once. See docs/deployment.md, "CPU and GPU images".
- **The Celery services in `deploy/compose/docker-compose.scheduler.yml` install
  CPU torch and `xgboost-cpu` first.** They run `pip install -r requirements.txt`
  at start-up inside `python:3.11-slim`, which on Linux resolved the same 20
  NVIDIA/CUDA packages the Dockerfiles no longer do. They do no GPU work.
- **The swarm console is in every edition** (owner ruling: "swarm
  console in all licenses, but swarm limits apply"). The live `/swarm` page
  and the swarm/trace API routes behind it (`/api/swarm/missions…`,
  `/api/agent-metrics`) were Professional and Enterprise; they now open to the
  open-source and Free editions too. `app.core.editions.swarm_console_gate()`
  is OPEN for every edition, `require_swarm_console` still answers 401 to an
  anonymous caller, `GET /api/capabilities` reports `features.swarm_console`
  enabled with the caller's clone limit in its message, and the chat's swarm
  story links to the live page in every edition. The clone limits are
  unchanged and still applied where the mission starts: 2 clones per mission
  on the open-source and Free editions, 16 on Professional, unlimited on
  Enterprise; `tests/test_swarm_console_gate.py` proves the third and the
  seventeenth clone are refused over the now-open route. docs/EDITIONS.md
  moves the console to "in every edition" and states the limits beside it.

- **The API authenticates a request before it validates it.** An anonymous
  request used to be answered by body or query validation (422 naming the
  missing fields) or by a router's own store and body checks (200, 400)
  before the handler looked at the caller. A gate in front of routing
  (`app/api/auth_gate.py`) now answers 401 first; a signed-in caller is
  validated exactly as before. Public without a token: `/health`, `/version`,
  `/api/capabilities`, `/analytics/config` and the local-auth sign-in routes.
- **`AVALOKA_DEPLOYMENT` declares who operates an install**: `self_hosted`
  (your own) or `avaloka_hosted` (the Avaloka-operated sites). It is read in
  one place (`app/core/editions.py` `deployment_state()`) by billing and plan
  caps, local auth, and the API docs gate. The Helm chart (`config.deployment`)
  and the Avaloka services in `deploy/compose/docker-compose.scheduler.yml`
  now default it to `self_hosted`; the quickstart already set it. **Upgrade
  note:** an install that sets nothing is *undeclared*: every check keeps the
  default it had before, and the server logs one warning at the first check.
  On `avaloka_hosted`, `/openapi.json`, `/docs`, `/docs/oauth2-redirect`,
  `/redoc` and `/debug/whoami` need a login; self-hosted and undeclared
  installs keep them public. See docs/deployment.md.
- **`conv_avaloka_behaviour_is_unmeasured` now passes only on a measurement**: a
  record per probe, its own question sent, the graph walked to its end, a model
  reached, no request without a recording. It used to pass once a factory with
  the right name returned.

### Fixed

- **A model-written hyperparameter no longer costs the user a training run.**
  gpt-oss wrote `max_features="auto"` into random-forest plans; scikit-learn
  removed that value (1.1 for trees, 1.3 for forests and boosting), the fit
  raised `InvalidParameterError`, and the user saw "Model training could not be
  completed". Every keyword now passes through `sanitise_estimator_params` in
  `app/agents/mta_v2/estimators.py`, which checks it against the estimator's own
  declared constraints. `"auto"` becomes `"sqrt"` for a classifier and `1.0` for
  a regressor, a number written as text is read as the number, and any other
  invalid value or unknown name is dropped so the default applies. Each change
  is listed in the run report ("Ignored invalid parameter X=Y for Z; used the
  default"), in the MLflow run (`parameter_notices`, and the values trained with
  as `hp_*`) and in the run's artifact metadata.

- **The batch-inference job starts on Ray 2.56.** It assigned to Data's
  resource limits, which are read-only there, and stopped with
  `AttributeError` before doing any work.
- **The quickstart starts and answers again.** Its `langgraph` service ran
  `langgraph dev` from an image that no longer had the command, and the API and
  graph server were not given one `LANGGRAPH_SERVICE_TOKEN`, so thread calls
  answered 401. The backend image is now built with the server's requirements
  and both services get the token. To run a published image there, use
  `avaloka-langgraph`, not `avaloka-api`.
- **MCP addresses are no longer published into the web UI's page.**
  `MCP_TOOL_BASE` and `MCP_API_BASE` are server-only: the browser names the
  logical target `mcp-tool` and the UI server resolves it. The same-origin
  proxy no longer accepts a URL in `X-Backend-Base`, and forwards only
  `GET /health` to the MCP service.
- **The connections health check works under the Helm defaults.** The chart
  now sets the UI server's `MCP_TOOL_BASE` to `config.mcpServerUrl`, else its
  own MCP Service; `webui.mcp.toolBase` still overrides it.
- **Inference API snippets show an address that can be called.** They used
  `http://127.0.0.1:9000` on every deployment. They now use the new public
  setting `PUBLIC_API_BASE` (chart: `webui.publicApiBase`; set by the
  quickstart), and show `<YOUR_API_URL>` when it is unset.
- **The dependency set closes the last advisory with a fix short of a major**
  (ported from 1.0.1). `soupsieve>=4.0.0` (marker `python_full_version >=
  "3.11.5"`, which its wheels require) closes the three ReDoS advisories
  against 2.10 (GHSA-6655-6qjp-jx7x, GHSA-7g44-g9rc-x53w, GHSA-mmhr-3c5m-f64f);
  beautifulsoup4 only floors it, so the resolver had to be told. The other
  1.0.1 moves (ray 2.56.0, mlflow 3.17.2, pyarrow 23.0.1, urllib3 2.8.0,
  s3fs/gcsfs 2026.6.0, dulwich 1.2.9) were already on this line. Still open,
  and why: cryptography stays 44.0.3 because langgraph-api caps it `<45` on
  every release the langgraph 0.x line admits; langchain/langgraph fixes ship
  only in their 1.x majors; chromadb and diskcache have no fixed release. The
  `requires-python <3.13` cap is now stated for what it is -- the CI matrix --
  not pyarrow 16.1.0, which no longer applies. T1.9 (`tests/k8s`) matches the
  Ray pin whatever its extras; it had looked for `ray[ml]==` since the extras
  became `[air,serve]`, and failed on every run.
- **Training RayJobs on KubeRay 1.6.2 never ran** (first live run of the Ray
  2.56 / KubeRay 1.6.2 / MLflow 3.17 upgrades, kind). Two defects,
  both before any training code: the manifest paired
  `shutdownAfterJobFinishes: false` with `ttlSecondsAfterFinished`, which
  KubeRay refuses at validation (`jobDeploymentStatus: ValidationFailed`), and
  KubeRay's own submitter pod -- labelled only by its batch Job -- was blocked by
  the chart's new Ray NetworkPolicy, so a job that passed validation retried
  into failure. The manifest drops the TTL (the hourly reaper removes finished
  CRs) and gives the submitter a labelled pod template running the cluster's own
  image; the policy admits `avaloka.ai/role: rayjob-submitter`
  (`app/infra/ray_training_job.py`, `deploy/helm/avaloka/templates/ray-networkpolicy.yaml`).
  KubeRay 1.6 injects the Ray auth token into the templated submitter itself.
- **The worker may read, apply and reap the shared RayCluster.** The Celery
  Role granted `rayjobs` but not `rayclusters`, and training on the shared
  cluster begins by listing the cluster (`ensure_shared_cluster`), so every
  chat-confirmed training failed with a Kubernetes 403 before any RayJob
  existed (`deploy/helm/avaloka/templates/rbac.yaml`). The grant is the
  worker's own calls: get/list/watch, create/patch (re-applying the manifest
  when the cluster is gone), delete (the idle reaper), and `rayjobs` delete for
  cancel and the hourly reaper.
- **The Ray image can read the chart's object store.** The training job loads
  its dataset with pandas/fsspec over `s3://`, and the chart's default store is
  S3-compatible (SeaweedFS), but the Ray image carried `gcsfs` only: the first
  training to reach the data died with `ImportError: Install s3fs to access
  S3`. `s3fs==2026.6.0` joins `app/agents/mta_v2/training_docker_image/requirements.txt`
  (the pin `requirements.txt` and the analysis RayJob already use).
- **Ray Train checkpoints land in the chart's object store.** The training
  job put `RunConfig(storage_path)` beside a `gs://` artifact root and otherwise
  under `/tmp/ray-results`, a path the head and worker pods do not share: on
  the chart's SeaweedFS store the first `train.report()` failed with "Unable
  to set up cluster storage" (after epoch 1 had trained and the MLflow run was
  open). `training_docker_image/ray_storage.py` resolves the path from the
  job's environment -- `RAY_TRAIN_STORAGE_PATH`, a `gs://` artifact root, an
  `s3://` artifact root or dataset, or `S3_ENDPOINT_URL` + `S3_BUCKET` -- with
  pyarrow's S3FileSystem pointed at the endpoint, and says single-node-only
  when it has to fall back to `/tmp`.
- **The API and worker pods learn their namespace.** `model_server_scaler.py`
  reads `POD_NAMESPACE` and fell back to `default`; the chart never set it, so
  the worker's model-server scale and idle-reap calls answered 403 on every
  release installed outside `default` (seen live: `cannot read scale of
  default/avaloka-model-server` from the `avaloka` namespace). Both containers
  now carry `POD_NAMESPACE` from the downward API (`templates/celery.yaml`,
  `templates/deployment.yaml`).
- **KubeRay operator install skips Helm's CRD pass** (`--skip-crds`): the CRDs
  are applied server-side just before, and Helm 4's own server-side apply of
  the large KubeRay CRDs timed out twice on a busy kind apiserver, failing the
  install with the CRDs already in place (`app/infra/ray_manager.py`).
  `docs/deployment.md` gains the 1.x -> 2.0 upgrade order for these versions.
- **The conversational agent passes all eleven product probes on the recorded
  model** (`openai/gpt-oss-120b` through OpenRouter; `tests/conversational/`,
  replayed through the compiled graph). An ambiguous question about results in
  hand is asked in code's words -- the planner's own measure check -- so no
  candidate figure reaches the reply; the direct reply sees the last three
  exchanges and keeps a verified figure when the user pushes another; a
  correction to the method ("you excluded refunds") always re-plans, with the
  original approach, the corrected one, the reason and the alternative written
  from code-read facts (a model's phrasing is used only when it keeps to them);
  new work asked with no dataset connected is stopped before the planner and
  the reply says what data is needed, that a prior artifact it refers to ("the
  cleaned dataset") does not exist yet, and the product's own time estimate;
  a delegated turn's hand-off line reaches the chat; a wrong premise is called
  wrong before the figures. Scorers: a digit inside a word is not a sense of
  scale, a non-breaking-hyphen "re-run" is a re-plan, saying a segment is absent
  is a refusal to invent, and the turn's every assistant message is graded.
  `known_defects.py` lists no `conv_product_*` entry any more.

### Removed

- **Milvus and pymilvus are removed; Layer 4 episodic memory is a pluggable
  backend, off by default.** `pymilvus` is no longer installed in any image, and
  the Milvus client, the Milvus chart template (standalone Milvus and its etcd),
  the `milvus:` values block, the root `docker-compose.yml` (etcd, SeaweedFS,
  Milvus, Attu) and the `milvus` entry of the data-stack installer are gone. The
  memory plane, the forget flows and the execution recorder now talk to the
  `EpisodicBackend` interface (`app/services/db/episodic_backend.py`); the one
  backend built in is `none`, chosen by `MEMORY_L4_BACKEND` (chart:
  `memory.l4Backend`), and a vector store plugs in by registering a backend. This
  changes nothing for a default install, which never ran Layer 4: recall
  returns nothing and a live analysis returns `memory_hints: null`. The
  forget and delete flows still succeed and report `skipped: no Layer 4 backend
  configured` for that tier, the production readiness check no longer asks for
  `pymilvus` or `MILVUS_*`, and the recorder task is no longer queued when there
  is no backend. If you ran Milvus, its data is not read any more and nothing
  replaces it in this release. An old `MILVUS_*` variable is ignored with one
  startup warning, and a values file that still sets `milvus.enabled` renders
  (the key is ignored; `NOTES.txt` says so). Renamed: the Celery task
  `record_execution_to_milvus` is now `record_execution_episode`, the setting
  `MILVUS_TOP_K` is `MEMORY_L4_TOP_K`, and the graph state field
  `milvus_context_id` is `episodic_context_id`; a task already queued under the
  old name when a worker is upgraded is dropped, as is a stored state read back
  without the new field (the default notebook is used). The chart now always
  sets `MEMORY_CIRCUIT_BREAKER_TIMEOUT` and `HF_HUB_OFFLINE` from
  `memory.circuitBreakerTimeout` and `memory.offlineEmbeddings`; before, they
  were rendered only when Milvus was enabled, so a default install ran without
  them.

## 2.0 pre-release notes

Notes written while the 2.0 line was in development, kept as written; everything
here is part of 2.0.0. The 1.7 development line, released publicly as **2.0**.
The public repository and the development line now carry the same number: `VERSION`,
`pyproject.toml`, the Helm chart, `avaloka --version` and `GET /version` all
say `2.0.0`, and the OSS edition no longer reports a separate 1.0.x line.
What 2.0 adds over 1.6 — the public swarm with per-clone telemetry, the agent
trace API and UI, the planner graph drawn from data operations, the DAB agents
and the benchmark harness — is itemised in
[docs/releases/2.0.md](docs/releases/2.0.md).

Image builds from this line publish `2.0.0` and `2.0` tags alongside the
branch, `sha-*` and content tags; the version comes from `VERSION`, so the 1.6
line keeps producing 1.6 tags.

The entries below are the 1.6-line fixes since 1.6.0 that 2.0 carries.
Every one is a change that broke, or would have broken, a clean install or a
first run.

### Security

- **Cloud storage keys are sealed, never stored in plaintext.** The UI wrote
  `access_key`/`secret_key` straight into `cloud_datasets` from two places, the
  table's CHECK allowed it, and the `encrypt_cloud_credentials` RPC -- callable
  by `anon` -- stored whatever text it was handed as "ciphertext" with no IV.
  Migration `20261116130000` drops the plaintext branch of the CHECK (added
  `NOT VALID`, so rows written earlier survive until sealed) and retires the
  RPC. `POST /api/cloud-connections` is now the one place a key enters the
  table, sealed in process under `DB_ENCRYPTION_KEY` (503 without the key,
  never a plaintext insert); both UI writers post there. Rows written before
  the migration are sealed at API start-up and by
  `python -m app.api.cloud_connections seal` (a dry run that prints counts
  only; `--apply` seals). Every reader (`get_cloud_connection`, the Ray job
  submitter, the Kubernetes secret builder, the planner) opens the keys in
  memory as before. **Hosted databases may hold plaintext rows today; run the
  dry run, then `--apply`.**
- **The MCP server's onboarding and admin routes require authentication.**
  `/customers/*`, `/admin/customers`, `/connect` and `/connections` were open
  to anyone who could reach the MCP server. They now take the customer's API
  key or the API's `MCP_SERVICE_TOKEN`, and are scoped to the caller's own
  connections; a deleted connection's key is refused at once. **Set
  `MCP_SERVICE_TOKEN` and rotate stored database credentials**; see the
  advisory in [SECURITY.md](SECURITY.md)
  (`app/mcp_server/customer_dbs.py`, `app/mcp_server/multi_tenant_mcp_server.py`).
- **Connections registered before owners existed keep working for transfers.**
  After the change above, the API's service could no longer fetch credentials
  for a connection bound to no owner, so database-to-database transfers from
  or into it failed. The service may now use such a connection on a user's
  behalf for status, test-connection and credentials only, and the first
  connect binds it to that user. Tested against real Postgres databases
  (`tests/test_customer_dbs_dta_e2e.py`).

### Changed

- **The deployment type is declared, and a failed plan lookup on a hosted
  deployment answers 503.** `AVALOKA_DEPLOYMENT` (`self_hosted` or
  `avaloka_hosted`) is now the one signal the plan gates, billing and the
  plan-lookup fail mode read (`app/core/editions.py`). The chart renders it
  from `config.deployment`, default `self_hosted`, and the scheduler compose
  file defaults it too. On `avaloka_hosted`, a plan lookup that fails refuses
  data transfer, model training and model inference with `503 plan check
  unavailable` (chat says the check could not run) instead of allowing them;
  it never asks the user to upgrade. Self-hosted and undeclared installs are
  unchanged: premium features are allowed, and an undeclared install logs one
  warning. See [Deployment type](docs/deployment.md#deployment-type)
  (`app/core/plan_gate.py`, `app/api/server.py`, `app/agents/planner.py`).

- **The LangGraph server has its own image, `avaloka-langgraph`.** It is the API
  image's build plus `langgraph-cli[inmem]` (`requirements-langgraph-server.txt`);
  the API image no longer carries the CLI, whose langgraph-api 0.5.x capped
  cryptography below 45 and held the API at 44.0.3 with four high advisories.
  The API now resolves cryptography 50. The chart's langgraph pod derives the
  image from `image.repository` (`avaloka-api` -> `avaloka-langgraph`, same
  tag); **if you push images to your own registry, push `avaloka-langgraph`
  too**, or set `langgraph.image.repository`. Running `langgraph dev` locally
  now needs `pip install -r requirements-langgraph-server.txt`.
- **Ray 2.56.0 and pyarrow 23.0.1, everywhere Ray is pinned.** The app client
  (`ray[air,serve]==2.56.0`), the cluster image (`rayproject/ray:2.56.0-py311`),
  the RayCluster/RayService/RayJob `rayVersion` fields, the MTA training and
  inference images, the DTA runtime and the per-user clusters' default image
  all name the same release; `tests/test_ray_version_alignment.py` walks the
  tree so none can drift again. Ray Train stays on V1 (`RAY_TRAIN_V2_ENABLED=0`
  in the images that run `ray_job.py`). `getdaft`, a shim for the `daft` the
  app already pins, is no longer listed; `python-jose` leaves the MCP
  requirements. mlflow 3.17.2, fsspec/s3fs/gcsfs 2026.6.0, urllib3 2.8.0,
  dulwich 1.2.9, pytest 9.1.1; the UI moves to zod 4 and its lockfile carries
  no known critical or high advisory.
- **MLflow and Ray require authentication and are cluster-internal.** The
  chart runs the tracking server as `mlflow server --app-name basic-auth`
  (`mlflow.auth`, on by default; the API image installs `mlflow[auth]`), with
  the admin credentials generated into the release Secret and handed to every
  client by `envFrom`/`secretKeyRef`; its NetworkPolicy admits only the api,
  langgraph, celery, celery-redbeat and Ray pods. Ray runs with
  `RAY_AUTH_MODE=token` (`ray.auth`, on by default): one generated token in the
  release Secret and in `<release>-ray-auth`, read by every Ray container, the
  autoscalers and the RayJobs' own Secrets; the app's dashboard calls send it
  (`app/infra/ray_auth.py`). **KubeRay operator 1.6.2 is required** (the first
  that reads the token from a named Secret); `install_kuberay_operator()`
  applies the CRDs server-side before upgrading it. The kind-only dashboard
  NodePort stays opt-in (`RAY_DASHBOARD_EXPOSE_NODEPORT=1`) and is
  token-checked. See [Ray and MLflow authentication](docs/deployment.md).

- **The Celery worker has its own Kubernetes service account identity.** The
  chart can annotate it for cloud workload identity
  (`celery.serviceAccount.annotations`), and its Role may create and watch
  RayJobs for scheduled Ray analyses (`celery.rbac.rayJobs`, on by default).


- **Python floor raised to 3.11, ceiling pinned below 3.13.**
  `app/services/session_service.py` uses `async with asyncio.timeout(...)`,
  added in 3.11; on 3.10 it raised `AttributeError`, `save_session` swallowed
  it and returned `False` — a silent loss of session state. The upper bound
  exists because `pyarrow==16.1.0` publishes no wheel past cp312, and without
  a cap pip tries to build Arrow C++ from source. `pyproject.toml`, the CI
  matrix, `scripts/install.sh` and `scripts/doctor.py` now all state the same
  range.
- **Default inference provider is OpenRouter**, resolved key-aware: OpenRouter
  if its key is present, else Groq, else OpenAI, else OpenRouter so the choice
  still reports itself. One key now fronts many models, instead of a first run
  requiring a Groq account specifically. An explicit `INFERENCE_PROVIDER` is
  never second-guessed, and Groq remains fully supported
  (`app/core/inference.py`).
- **SQLAlchemy's upper cap removed and `psycopg[binary]` added.** SQLAlchemy
  2.1 changed which DBAPI a bare `postgresql://` URL selects — psycopg2 on
  2.0.x, psycopg v3 on 2.1.x — so the v3 driver must be installed for that URL
  to keep working (`requirements.txt`).

### Fixed

- **`avaloka train` works on a text-label target.** A classification target
  of words -- `healthcare_dataset.csv --target "Test Results"`, the example in
  `docs/INSTALL.md` -- crashed with "Cannot cast array data from dtype('O') to
  dtype('int64')". Labels were encoded only when the column's dtype was
  `object`, and the target arrived as pandas' string dtype. Any non-numeric
  label is now encoded (`avaloka/modeling.py`).
- **pandas is capped below 3** in `pyproject.toml`, `requirements.txt` and
  the five image/server requirements files. `>=2.0` let a clean install pick
  3.0.6, on which the hermetic gate fails 13 more tests (preparation agent,
  PII, null policy, local inference): pandas 3 reads text as its own `str`
  dtype and much of the code asks `dtype == object`.
  `tests/test_pandas_ceiling.py` keeps the cap in every file.
- **A null-like word in a spreadsheet stays a category in the CLI.**
  The CLI's Excel reader read `None`, `NA`, `N/A` as missing in every column;
  it now follows the CSV rule, and that rule also recognises
  pandas 3's `str` dtype (`avaloka/io/loader.py`,
  `file_handler/null_policy.py`).
- **The CLI no longer answers a measure it could not find with a row count.**
  "Total revenue by region" over `gross_revenue` and `net_revenue`
  counted rows per region and reported `status="answered"`; it now reports
  `limited` and names the candidate columns. Count goals and goals that name
  the column are answered as before (`avaloka/goal_analysis.py`).

- **A model that does not beat its baseline is no longer announced as a success.**
  Training through the API reported "The training was successful" and offered
  predictions for a model below its trivial baseline (accuracy 0.627 vs 0.668),
  although the evaluation report said so. The report now states the comparison
  and says not to use the model; the claim verifier also rejects success wording
  for a below-baseline model (`app/agents/mta_v2/agent.py`,
  `app/agents/claim_verifier.py`).
- **The claim verifier catches a wrong "lowest" or "highest".** "The west region
  has the lowest at 68.12" passed beside a result whose minimum was 67.73. A new
  check compares each superlative with the result column the figure came from.
- **`tool_choice` is now chosen per provider**, not per client class. `local`,
  `openrouter` and `openai` all build the same `ChatOpenAI`, so the class name
  cannot tell them apart, and the two that matter need opposite values:
  OpenRouter rejects `required` (measured: 0/3 tool calls, 3/3
  `finish_reason="error"`), while Ollama returns prose instead of a tool call
  without it. `tool_choice_for_provider()` in `app/core/inference.py` keys the
  decision on the provider.
- **The planner and MTA broke when no API key was set at all** —
  `TOOL_CHOICE` was left unbound, so the code raised `NameError` instead of
  reporting a disabled LLM.
- **Training through the API works without MLflow configuration.** The trainer
  and the model endpoints defaulted to MLflow's file store, which the pinned
  MLflow refuses to write; every training turn failed and `GET /api/models`
  returned 500 unless `MLFLOW_TRACKING_URI` was set. Both now default to a
  local SQLite `mlflow.db` (`app/agents/mta_v2/tracking.py`), and the variable
  is documented in `docs/INSTALL.md`.
- **The API image runs the dependency set it pins.** An unpinned
  `pip install langchain-google-vertexai` after the requirements upgraded
  langchain-core to 1.x and pyarrow to 23 inside the published image. It is
  removed (Vertex is optional; see `requirements-cloud-llm.txt`), the build now
  runs `pip check`, and the arm64 image gets an arm64 `kubectl` instead of an
  amd64 binary it could not execute (`deploy/docker/Dockerfile.api`).
- **A cold clone could not install.** `requirements.txt` pinned plain
  `psycopg2`, which publishes no wheels, so pip built it from source and the
  install died.

### Added

- **A Ray jobs panel** in the UI, backed by a `ray_jobs` table (a new Supabase
  migration, also applied by the Helm chart). Scheduled analyses that are not
  Ray jobs run in an executor pod.
- **Auto Insights across several datasets or sheets** in one analysis.
- **The benchmark declares its known defects**, and its exit code follows
  them strictly, as `xfail(strict=True)` does: a declared run that fails
  does not fail the run; an undeclared failure does, as before; a declared
  run that passes fails it too, until its entry is removed. Before this, the
  eleven known-red runs made the pull-request Benchmark Scorecard step and
  the public CI `benchmark` job red on every pull request, so a real
  regression looked the same as the known ones. The scorecard's counts do
  not change; `--strict` restores exit 1 on any failure
  (`avaloka/benchmark/known_defects.py`).

- **A live CI tier**, because a hermetic gate cannot see provider behaviour:
  `.github/workflows/live-provider-weekly.yml` calls real hosted providers and
  `live-local-model-nightly.yml` exercises a local model server, both driving
  `tests/live/`. Neither runs on pull requests, so a provider outage cannot
  redden a PR.
- **The public tree is now generated**, not hand-maintained:
  `scripts/generate-oss.sh` builds it from the development line per
  `oss/manifest.yaml`, which carries eight exclusion rules — several covering
  whole directories — plus an overlay and a set of assertions the generated
  tree must satisfy. Editing the public tree directly is not supported: the
  next generation overwrites it. Publishing is one squash commit on top of the
  public `main`; the intermediate `oss/1.6` branch and the generator's `--write`
  mode are retired, and the dry run compares against the published tree. See
  [`docs/oss-branch-model.md`](docs/oss-branch-model.md).

### Removed

- **Four documents retired from `docs/`**, all stale on both branches rather
  than merely internal: `OSS_LAUNCH_READINESS.md` (a launch plan for a date
  that has passed, naming internal project identifiers, with its go/no-go
  boxes unticked), `TEST_PLAN-1.5.2.md` and `TEST_REPORT-1.5.2.md` (58 KB of
  QA material for the 1.5.2 Kubernetes deployment work, three of whose four Day-0
  blockers are now false), and `TASK-conversational-friendliness.md` (an
  internal ticket measured against a harness that is not on this branch). Git
  history keeps all four. [`docs/DOCS_MAP.md`](docs/DOCS_MAP.md) is the new
  index of what remains.

### Known issues

- **Celery's soft time limit is above its hard limit** (1860 s and 1800 s in
  `app/core/celery_app.py`), so a long task is stopped at 30 minutes without
  the soft-limit warning that lets it clean up. A fix is in progress.

- **A multi-sheet workbook is read from its longest sheet**, in the upload
  path (`file_handler/excel_connector.py::_resolve_sheet`), whatever the
  question is about. On a 10-K-style workbook that is the balance sheet when
  the question is about the income statement; a workbook whose decoy sheet
  is longer than its answer sheet is read off the decoy. The frame parses
  cleanly, so nothing in the result says so. Workaround: upload the sheet on
  its own. The fix is to choose the sheet where the question is; the eight
  tests that grade it are strict xfails in
  `tests/test_spreadsheet_comprehension_upload_path.py`.
- **The CLI's spreadsheet reader handles fewer shapes than the upload
  path**: two-row and merged headers, footnote markers, subtotal and total
  rows, a second table below the first, `(1,234)` negatives and a
  "thousands" scale stated in a title are not understood. Ten benchmark
  tasks measure this and fail, as does the check that the conversational
  benchmark does not yet drive the product. The eleven are declared in
  `avaloka/benchmark/known_defects.py`: they still count as failures in the
  scorecard (39/50), but no longer fail the run. See
  [`docs/benchmarks.md`](docs/benchmarks.md).
- **MinIO's images are not currently pullable** from the registries the Helm
  chart points at, including by digest, so the chart's default in-cluster
  object store does not come up unaided. A migration to an alternative object
  store has been proposed but is **not merged**.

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
  the 2.0.0 entries above. **The Ray cluster image and both Ray CRs now say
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
  the 2.0.0 entries above.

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
  settings are listed under the 2.0.0 entries above.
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

## [1.0.0] — first public release

The first tagged release of this repository. It is built from the same source
as the 1.6 development line and contains every change recorded in the
[1.6.0] entry and in the 2.0.0 entries above, which carry that line's notes;
those headings keep the numbers they were written under. Builds of `main` published before this release carried no tag and
reported their version as `1.6.0`.

- **Security.** 1.0.0 includes the fix for the MCP server advisory in
  [SECURITY.md](SECURITY.md): the onboarding and admin routes require the
  customer's API key or the API's `MCP_SERVICE_TOKEN`. **Upgrading from a build
  of `main` from before this change:** set `MCP_SERVICE_TOKEN` to the same value
  on the API and the MCP server, and rotate the database credentials stored in
  the MCP server.
- **Security: generated code no longer runs with the server's secrets.** The
  model-written analysis script, the data-transfer sample preview and the
  validator's trial run inherited the server's environment (provider keys,
  database passwords, `DB_ENCRYPTION_KEY`, `MCP_SERVICE_TOKEN`, Supabase keys),
  and the trial run executed inside the server process. All three now run in a
  child process with an allowlisted environment and a private home directory;
  the trial run also has a time limit (`AVALOKA_VALIDATION_TIMEOUT`) and, on
  Linux, a memory limit (`AVALOKA_VALIDATION_MEMORY_MB`).
- **Security: the `/execute` service is authenticated, cluster-internal and
  sandboxed.** Earlier builds could deploy `app/infra/python_app` at run time
  when a chat message mentioned deploying or a cloud: a service that ran
  `exec()` on the request body with no authentication, behind a `LoadBalancer`
  Service, with the namespace's default ServiceAccount token mounted. It is
  removed. The replacement (`executeService` in the Helm chart, off by default)
  requires `EXECUTE_SERVICE_TOKEN` on every request, is `ClusterIP` only with a
  NetworkPolicy, has no ServiceAccount token, and runs each request in a
  sandboxed child process. Provisioning now needs an explicit request and a
  confirmation. See the advisory in [SECURITY.md](SECURITY.md): **if an
  earlier build created the `infra-agent` Deployment, the `infra-agent-service`
  Service or the `infra-agent-config` ConfigMap in your cluster, delete them**,
  rotate what the namespace's default service account could reach, and review
  the load balancer's logs.
- **A connection saved under a different `DB_ENCRYPTION_KEY` is reported, not
  lost.** After the key changed, such connections vanished from listings and
  another user could register the same id over them. They are now listed to
  their owner as needing re-registration, and nobody else can take their id.
- **One version number.** `VERSION`, `pyproject.toml`, the Helm chart's
  `version` and `appVersion`, `avaloka --version` and `GET /version` all read
  1.0.0.
- **Images.** The `v1.0.0` tag publishes the four images under
  `ghcr.io/guruvaidev/` (`avaloka-api`, `avaloka-ui`, `avaloka-ray`,
  `avaloka-functions`) tagged `1.0.0` and `1.0`
  (`.github/workflows/images.yml`).
- **What it does**, in the words of the [README](README.md): a team of
  specialist agents that takes a dataset from raw rows to a served model and
  checks its own work before it reports a result. Generated code is validated
  before it runs, a trained model must beat a trivial baseline, and the numbers
  in each answer are checked against the results that were computed. It runs
  from a laptop CLI, fully offline, up to Ray/KubeRay on any Kubernetes
  cluster through one Helm chart, with the model provider of your choice.
- **Known issues** are listed in the 2.0.0 entries above.

## [1.6.0]

The 1.6 development line. Numbered to match `VERSION`, the Helm chart and the
version `GET /version` serves — those had drifted to five different answers
(DEFECT E14.01), and a release bump now moves them together.

### Fixed

- **A forgeable auth stack shipped as the chart default** (DEFECT E9.19, P0).
  `values.yaml` enabled in-cluster Supabase with Supabase's *published* demo
  signing key, which `secret.yaml` adopts as the API's `SUPABASE_JWT_SECRET` —
  so anyone could mint a `service_role` token. Supabase is now off by default,
  credentials ship empty, and the chart refuses to render if you enable it
  without supplying your own.
- **One test file aborted the whole test suite.** A module-level `sys.exit(1)`
  in `tests/planner_graph_agent/` made pytest report INTERNALERROR and run
  nothing at all, which is why CI could not pass.
- **The API server no longer imports Daft to start.** Daft was imported at
  module scope for a single availability flag; on any interpreter whose wheel
  does not match the CPU, that import raises SIGILL rather than ImportError and
  kills the process.
- **Vendored loader copies had drifted 96 lines** — the inference image was
  missing the non-UTF-8 encoding fallback entirely, so a CSV that loaded in the
  agent failed in the deployed service.

### Changed

- Images publish to GHCR with content-addressed tags, so a deployment pulls what
  already exists instead of rebuilding it.
- `scripts/doctor.py` reports whether the environment will actually work,
  including an x86_64-under-Rosetta Python, which breaks native wheels in a way
  that looks like a hang.

## [0.2] — 2026

Avaloka as an agentic team of data scientists that takes any dataset from raw
data to model inference.

### Added

- **Multi-agent workflow** on LangGraph: Planner, Planner Graph, Summarizer,
  Sampling, Profiling, Coder, Validator, Execution, Data Transfer (DTA), Model
  Training (MTA v1 & v2), Visualization, and Scheduler agents coordinating
  through one shared `ETLState`.
- **Pseudocode-first code authoring** with a three-layer validation gate
  (syntax, schema-aware static analysis, logical LLM review) and deterministic
  fallbacks when the LLM is unavailable.
- **Multi-mode execution** — local, Kubernetes Job, or Ray cluster — chosen
  automatically from plan context and analysis fidelity.
- **Kubernetes deployment on any cluster** via a multi-cloud provider
  abstraction (local `kind`, GKE, EKS) behind a single `provision` / `connect`
  bootstrap, with a Helm chart, Ray/KubeRay integration, and a one-command
  `make up`.
- **Ray Serve inference-as-a-service** (`RayService`) and an MTA v2 managed
  inference path.
- **React.js web UI** (built with Lovable) in the `ui/` directory, backed by a
  local Supabase database, over the REST API.
- **Mission-planning CLI** (`python -m app.interfaces.cli.main`) and an **MCP
  server** sharing one core with the REST API, plus a multi-tenant MCP server
  for customer database connections.
- **Data connectors** for CSV, Excel, Parquet, Avro, Delta Lake, Apache Iceberg,
  JSON, and XML.
- **Sampling & profiling** (Daft-powered portfolio samples, semantic profiling)
  and **RAG-powered code retrieval**.
- **Asset persistence** to GCS/S3 with signed-URL retrieval; MLflow experiment
  tracking and model registry; Celery/RedBeat scheduling.
- **Open-source project setup**: Apache-2.0 license, documentation set
  (architecture, deployment, API, CLI, testing, version matrix), and
  contribution/security/conduct guides.

### Roadmap

*As stated at the time. Two of these have since moved — see Unreleased.*

- Azure AKS provider. **Done**: `app/infra/providers/azure_aks.py`, wired into
  `app/infra/providers/factory.py`.
- CLI remote mode (`--endpoint`) to drive a deployed backend. **Partly done**:
  the mission-planning CLI (`python -m app.interfaces.cli.main`) takes
  `--endpoint`, defaulting to `AVALOKA_API_URL`; the `avaloka` console script
  does not.
- Loading real trained models into the Ray Serve inference app by default.
  **Still open**: `app/serve/inference.py` reports its backend as
  `deterministic-stub` when no model is loaded, which keeps the platform
  exercisable without claiming a model is being served.
