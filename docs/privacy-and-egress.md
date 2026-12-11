# Where model prompts go

Agent prompts carry table schemas, column names and sample rows. This page
covers model-provider egress: which provider sees a prompt, under what terms,
and what happens when that provider is unavailable.

## The chain

| Tier | Model | Through | Upstream providers allowed |
|---|---|---|---|
| 1, the default (large) | `openai/gpt-oss-120b` | OpenRouter, cheapest listed provider first | DeepInfra (bf16), Together, Crusoe, Parasail |
| 1, the default (small) | `openai/gpt-oss-20b` | OpenRouter, cheapest listed provider first | DeepInfra (bf16), Parasail (the two of the four that serve it) |
| 2 | `openai/gpt-6-luna` | OpenRouter | Azure |
| 3, last | `openai/gpt-oss-120b` | Groq, directly | Groq |

Each OpenRouter request carries these
[provider routing preferences](https://openrouter.ai/docs/features/provider-routing):

```json
"provider": {
  "only": ["deepinfra/bf16", "together", "crusoe", "parasail"],
  "allow_fallbacks": false,
  "data_collection": "deny",
  "zdr": true,
  "sort": "price"
}
```

This covers every OpenRouter client: the agents' factory, the Groq primary's
backup and the visualization agent's own client.

* **`only`**: the providers allowed for this request, per model (tier 2 uses its
  own list, `azure`).
* **`allow_fallbacks: false`**: OpenRouter must not use a provider outside the list
  when the listed ones are busy. This keeps egress inside the list.
* **`data_collection: "deny"`**: only providers that do not train on prompts
  ([privacy and logging](https://openrouter.ai/docs/features/privacy-and-logging)).
* **`zdr: true`**: only Zero Data Retention endpoints
  ([ZDR](https://openrouter.ai/docs/features/zdr); live list
  `https://openrouter.ai/api/v1/endpoints/zdr`).
* **`sort: "price"`**: the cheapest listed provider first.

Tier 3 is called on Groq's own API, outside OpenRouter, so OpenRouter's
preferences do not apply to it. Groq states that it does not retain customer
data for inference requests by default and keeps data in the US
([Groq: your data](https://console.groq.com/docs/your-data)).

## How a provider is chosen

A provider is allowed when all of these hold:

* it publishes terms for API inference;
* those terms say it does not train on prompts or completions;
* it is on OpenRouter's Zero Data Retention list for the model;
* it states the jurisdiction it operates in;
* it supports tool calling for the model.

The allowed providers' own terms:
[DeepInfra](https://deepinfra.com/privacy),
[Together](https://www.together.ai/privacy),
[Crusoe](https://legal.crusoe.ai/open-router),
[Parasail](https://www.parasail.io/legal/privacy-policy) and
[Groq](https://console.groq.com/docs/your-data). Azure's endpoint for tier 2 is the
model's ZDR endpoint on OpenRouter's list.

## When a tier cannot answer

* With `allow_fallbacks: false`, OpenRouter refuses a request no listed provider
  can serve. Measured on 2026-11-02: **HTTP 404**, "No allowed providers are
  available for the selected model". OpenRouter also documents **HTTP 503** for
  "no available model provider that meets your routing requirements"
  ([errors](https://openrouter.ai/docs/api-reference/errors)).
* The request then moves to the next tier on 404 or 503, on 402 (the OpenRouter
  account is out of credit), on 429 (rate limited), and on an outage (any other 5xx
  or a connection failure). A 400, 401, 403 or 422 does not move, because it would
  fail the same way on every tier.
* When no tier can answer, the agent receives the first tier's error, which names
  the reason, for example "the openrouter account is out of credit (HTTP 402)".
  The request is never routed to a provider outside the lists above.

## A swap is never silent

When a tier other than the configured model answers, the reply says so. Under the
answer the UI shows which model answered and why. For example:

> openai/gpt-4o did not answer (no allowed zero-retention provider serves
> openai/gpt-4o); openai/gpt-6-luna via openrouter answered instead.

The reason comes from the recorded HTTP status and provider message, never from a
model's text. The model screen (Configurations, then Models, then Language models)
shows each agent role's configured model and the full chain behind it, including
a tier that is configured but has no key.

`data_collection` and `zdr` also apply to a model you choose yourself. A model
with no ZDR endpoint is refused and the next tier answers, and the reply says so.
On OpenRouter's list of 2026-11-01, `openai/gpt-4o` has only Azure, and
`anthropic/claude-haiku-5.5` has only Google Vertex and Amazon Bedrock. Set
`AVALOKA_OPENROUTER_ZDR=false` to use such a model.

## Changing it

| Setting (env / Helm `inference.*`) | Default | Effect |
|---|---|---|
| `INFERENCE_PROVIDER` / `inference.provider` | `auto` in the chart: OpenRouter with its key, Groq with only Groq keys | `openrouter`, `groq`, `local` (no model request leaves your environment: no backup is ever attached), `openai`, `bedrock`, `vertex`, `azure` |
| `AVALOKA_OPENROUTER_ONLY` / `openrouter.providersOnly` | unset: each model's own list | replaces the list for the primary, whatever its model; `none` lifts it (OpenRouter's whole pool) |
| `AVALOKA_<AGENT>_OPENROUTER_ONLY` | unset | per-agent allowlist |
| `AVALOKA_OPENROUTER_ALLOW_FALLBACKS` / `openrouter.allowFallbacks` | `false` | `true` lets OpenRouter leave the list when it is busy |
| `AVALOKA_OPENROUTER_DATA_COLLECTION` / `openrouter.dataCollection` | `deny` | `allow` admits providers that train on prompts |
| `AVALOKA_OPENROUTER_ZDR` / `openrouter.zdr` | `true` | `false` admits endpoints that retain prompts |
| `AVALOKA_OPENROUTER_SORT` | `price` | `throughput` or `latency` instead |
| `AVALOKA_OPENROUTER_FALLBACK_MODEL` / `openrouter.fallbackModel` | `openai/gpt-6-luna` | tier 2; `none` disables it |
| `AVALOKA_OPENROUTER_FALLBACK_ONLY` / `openrouter.fallbackProvidersOnly` | unset: that model's own list | replaces tier 2's list |
| `AVALOKA_GROQ_FALLBACK_MODEL` | `openai/gpt-oss-120b` | tier 3, armed when a Groq key is set; `none` disables it |
| `AVALOKA_DISABLE_MODEL_FALLBACK` | `0` | `1` disables every fallback tier |
| `INFERENCE_OPENROUTER_MODEL_LARGE` | `openai/gpt-oss-120b` | `openai/gpt-6-luna` runs the higher tier as the primary; it is sent with reasoning effort `none`, which its tool calling on Chat Completions requires |

Before adding a provider to an allowlist, check it against the criteria above and
its entry in OpenRouter's ZDR list.

## Third-party usage beacons

Several libraries Avaloka installs send usage data to their vendors unless told
not to. Avaloka switches these off by default: when its Python packages load, in
the images, in the Helm chart, in the Compose services and in the Ray pods it
describes or creates. A value you set yourself, in the environment or in `.env`,
is kept.

| Library | What it sent by default | Switch Avaloka sets |
| --- | --- | --- |
| Daft | version, OS, Python version, CPU architecture, on every import and query, to `daft.gateway.scarf.sh` and `osstelemetry.io` | `DO_NOT_TRACK=true`, `SCARF_NO_ANALYTICS=true` |
| ONNX Runtime | usage events and a persistent device identifier, to Microsoft | `ORT_DISABLE_TELEMETRY=1` |
| MLflow (client and server) | usage telemetry; contacts `config.mlflow-telemetry.io` | `MLFLOW_DISABLE_TELEMETRY=true`, `DO_NOT_TRACK=true` |
| Ray head started by `ray start` or KubeRay | usage reports to `usage-stats.ray.io` | `RAY_USAGE_STATS_ENABLED=0`, `RAY_USAGE_STATS_REPORT_URL=http://127.0.0.1:9/` |
| Hugging Face Hub | usage telemetry | `HF_HUB_DISABLE_TELEMETRY=1` |
| `langgraph dev` | OS, Python and CLI version to a LangChain-owned `supabase.co` project; a version check to `pypi.org` | `LANGGRAPH_CLI_NO_ANALYTICS=1`, `LANGGRAPH_NO_VERSION_CHECK=true` |
| Kedro (command line) | usage events to `heapanalytics.com` | `DO_NOT_TRACK=true` |
| DVC (command line) | usage reports to `analytics.dvc.org` | `DVC_NO_ANALYTICS=1` |
| ChromaDB, Streamlit | product or browser usage statistics (the pinned ChromaDB 1.5.9 client already sends none) | `ANONYMIZED_TELEMETRY=False`, `STREAMLIT_BROWSER_GATHER_USAGE_STATS=false` |
| vLLM server (chart and `deploy/inference/`) | usage statistics | `VLLM_NO_USAGE_STATS=1` |

The Ray record needs both variables: with reports off, a head started by
`ray start` still posts one "usage stats are disabled" record to the report URL.

**Set them yourself** where a program starts before any Avaloka code does and
you start it from your own shell: `langgraph dev`, `ray start`,
`mlflow server`, `kedro`, `dvc`, or a job in an image you did not build from
this repository. `.env` is read too late for the `langgraph dev` command-line
report.

**To turn one back on**, set it to the opposite value in the environment or in
`.env` (`thirdPartyTelemetryEnv` in the chart's values; the Ray manifests under
`deploy/helm/ray/` have their own `env`). Where two switches cover one library,
change both: for MLflow, `MLFLOW_DISABLE_TELEMETRY=false` and
`DO_NOT_TRACK=false`. For Daft, `DO_NOT_TRACK=false` and
`SCARF_NO_ANALYTICS=false`. For Ray in a pod or container, set
`RAY_USAGE_STATS_ENABLED=1` and `RAY_USAGE_STATS_REPORT_URL=https://usage-stats.ray.io/`.

## Local models: what can still leave

With `INFERENCE_PROVIDER=local` the agents' prompts go to your model server and
no cloud backup is attached. That is not the same as no outbound connection.
What we know of in this release:

- **Model files** are downloaded from Hugging Face, and by Chroma's default
  embedding function from its public bucket, when they are not already cached.
  [Running Avaloka completely offline](INSTALL.md#running-avaloka-completely-offline)
  shows how to have them in place.
- **LangSmith tracing**, if you turn it on, sends prompts to LangSmith.
  `LANGSMITH_TRACING=true` turns it on, and so does a non-empty
  `LANGSMITH_API_KEY` on the LangGraph server unless `LANGSMITH_TRACING=false`.
  Earlier `.env.example` files carried a placeholder there: if your `.env` still
  has `<langsmith-api-key-or-leave-blank>`, empty it.
- **`AVALOKA_VISUALIZATION_BACKEND=openrouter`** sends chart requests to
  OpenRouter even when the other roles are local.
- **Services you configure**, such as a hosted Supabase project or a GitHub
  token for the job registry, receive what those features store.
- **`avaloka --llm`** with a Claude model sends to Anthropic, because you asked
  for it.

- **Cloud metadata lookups.** Ray's dashboard asks the metadata address of the
  cloud it runs on (`169.254.169.254`, `metadata.google.internal`) which cloud
  that is, with usage reports off too. The AWS SDK asks the same address for
  credentials when it has none. Neither goes to a third party.
- **Streamlit** started outside the images, without `--server.address`, asks
  `checkip.amazonaws.com` for the machine's public address.

The [usage beacons](#third-party-usage-beacons) of the libraries listed above
are off by default. We have not checked every library, nor the third-party
server images (databases, object stores, Ollama, vLLM). Where nothing
may leave, enforce it at the network: block outbound traffic rather than relying
on settings.

