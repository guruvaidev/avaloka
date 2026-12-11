# Custom inference stack — local & multi-cloud LLM backends

Avaloka's agents (planner, coder, validator, summarizer, viz, profiling, MTA,
DTA) are **provider-agnostic**. Every agent builds its LLM through
`app.core.inference.build_chat_model()`, which returns a LangChain chat model
for the configured backend. The agent code — prompts, tool definitions, control
flow — is identical across backends; only the endpoint changes.

Nothing here changes planner/agent behavior. Groq remains the default; the rest
is opt-in via `INFERENCE_PROVIDER`.

## Supported providers

| `INFERENCE_PROVIDER` | Backend | Client | Typical use |
|---|---|---|---|
| `groq` (default) | Groq Cloud | `ChatGroq` | Hosted, fast, default |
| `local` | In-cluster Ollama (CPU) / vLLM (GPU) | `ChatOpenAI` (OpenAI-spec) | Laptop/kind; on-prem; no vendor |
| `openai` | OpenAI or any OpenAI-spec endpoint | `ChatOpenAI` | Hosted OpenAI-spec |
| `openrouter` | OpenRouter | `ChatOpenAI` | Broad model catalog |
| `bedrock` | AWS Bedrock | `ChatBedrockConverse` | AWS-native |
| `vertex` | GCP Vertex AI | `ChatVertexAI` | GCP-native |
| `azure` | Azure OpenAI / Azure AI | `AzureChatOpenAI` | Azure-native |

Selection precedence (most specific wins): `AVALOKA_<AGENT>_PROVIDER` →
`INFERENCE_PROVIDER_<ROLE>` (`PLANNING`/`CODING`/`VIZ`) → `INFERENCE_PROVIDER` →
`groq`. If the selected provider is not configured, the agent falls back to its
deterministic path — exactly as it did when a `GROQ_API_KEY` was missing.

## Local model choice: Granite 4.0 3B by default, gpt-oss-20b as the quality option

| | Default: `granite4:3b` | Quality option: `gpt-oss:20b` |
|---|---|---|
| Publisher / licence | IBM, Apache-2.0 | OpenAI, Apache-2.0 |
| Ollama digest | `89962fcc7523` (weights blob `6c02683809a8`) | `f38aa0c53da5` (weights blob `8ecb5d4ad617`) |
| Download | 2.1 GB (Q4_K_M) | 13 GB (MXFP4) |
| Resident memory (measured) | 2.5 GB at 4k, 2.9 GB at 8k, 5.0 GB at 32k, 13 GB at 128k | 12 GB at a 4k to 32k context, 13 GB at 128k |
| Speed (measured, Apple silicon) | about 85 tokens/s | a reasoning model: see Reasoning below |
| Context length | 131072 | 131072 |
| Capabilities (`ollama show`) | completion, tools | completion, tools, thinking |

Both licence layers are the unmodified Apache License 2.0 text (11,358 and 11,353
bytes, read from the model blobs; sha256 prefixes `cfc7749b96f6` and
`f60356777647`). Plan on about **5 GB of memory at the 32k context the manifests
serve, and 2.1 GB of disk** for the default, and **16 GB of free memory and
14 GB of disk** for the quality option. To use the quality option:

```bash
ollama pull gpt-oss:20b
INFERENCE_LOCAL_MODEL_LARGE=gpt-oss:20b
INFERENCE_LOCAL_MODEL_SMALL=gpt-oss:20b
```

On a cluster also raise the Ollama pod's memory (the defaults are sized for
Granite: request 8 Gi, limit 12 Gi): `--set
localLLM.ollama.resources.requests.memory=16Gi --set
localLLM.ollama.resources.limits.memory=24Gi`.

What the models ask of the server:

- **Context length.** Ollama sizes the key-value cache to the context it is
  given, and the model's own limit is 128k. Granite grew from 2.5 GB at 4k to
  13 GB at 128k; gpt-oss barely moves (12 GB to 13 GB). Cap it for a small
  server with `OLLAMA_CONTEXT_LENGTH=32768`; `ollama-cpu.yaml` and the chart set
  it. Not verified: that variable was not exercised on the server used for the
  measurements above, which were taken by passing `num_ctx` per request.
- **Tool calling.** The agents drive the model through OpenAI tool/function
  calls and strict JSON (`bind_tools`, `tool_choice="required"`). Both models
  return structured `tool_calls` through Ollama's OpenAI endpoint. Ollama accepts
  `tool_choice="required"` but does not enforce it: with a request that leaves a
  needed argument open, gpt-oss answers in prose and asks for it instead of
  calling the tool. The model training agent's retry note
  (`TOOL_CALL_REQUIRED_NOTE`) is what recovers that turn.
- **Reasoning.** Granite does not reason; nothing is sent to it. gpt-oss is a
  reasoning model. Its thinking is returned in a separate field, not in the
  reply, so nothing strips a `<think>` block. It thinks at `medium` effort unless
  told otherwise, which costs seconds on a short turn (measured: a two-sentence
  answer took 4.3 s and 247 tokens at the default, 1.5 s and 81 tokens at
  `reasoning_effort="low"`). The local provider therefore sends
  `reasoning_effort="low"` to a `gpt-oss...` tag, bare (`gpt-oss:20b`) or
  hosted (`openai/gpt-oss-...`), and to no other model. Change it with
  `INFERENCE_LOCAL_REASONING_EFFORT` (`low`, `medium`, `high`).
- **A model you run never gets a cloud backup**, for either model; see
  `docs/privacy-and-egress.md`.

Swap the model any time: it is pure configuration
(`localLLM.model` / `INFERENCE_LOCAL_MODEL_*`); the agents do not change. A
tag that ships as a default (code, chart values, manifests) must be on the
licence allowlist in `tests/test_local_model_licence.py`, with its licence
beside it; only Apache-2.0, MIT and BSD licences pass.

**Upgrading an existing install.** A cluster that already pulled an earlier
default keeps serving it until upgraded: the old tag stays in the Ollama model
store and any `INFERENCE_LOCAL_MODEL_*` or `localLLM.model` override you set
still names it. To move, upgrade the chart (or re-apply `ollama-cpu.yaml`) so
the pod pulls the new tag on start (a 2.1 GB first pull, and the pod now asks for
8 Gi of memory instead of 16 Gi), or pull it by hand with `ollama pull granite4:3b`, set
`INFERENCE_LOCAL_MODEL_*` to that tag, and `ollama rm` the old tag once nothing
uses it.

## Laptop / kind (CPU, no GPU)

Serves the default model (`granite4:3b`) via Ollama's OpenAI-compatible API.

**Standalone manifests:**

```bash
kubectl apply -f deploy/inference/ollama-cpu.yaml
kubectl rollout status deploy/avaloka-local-llm --timeout=600s   # first run pulls ~2.1GB
```

Then point the backend at it:

```bash
INFERENCE_PROVIDER=local
INFERENCE_LOCAL_BASE_URL=http://avaloka-local-llm:11434/v1
INFERENCE_LOCAL_MODEL_LARGE=granite4:3b
INFERENCE_LOCAL_MODEL_SMALL=granite4:3b
```

**Via the Helm chart** (wires the backend env automatically):

```bash
helm upgrade --install avaloka deploy/helm/avaloka \
  --set localLLM.enabled=true \
  --set inference.provider=local
```

**Smoke test** the endpoint:

```bash
kubectl port-forward svc/avaloka-local-llm 11434:11434 &
curl -s http://localhost:11434/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"granite4:3b","messages":[{"role":"user","content":"ping"}]}'
```

## GPU nodes (vLLM)

Serves via vLLM (OpenAI-spec) on a GPU node pool with the NVIDIA device plugin.
The GPU manifest serves the quality option, `openai/gpt-oss-20b`, not the Granite
default: a GPU holds it easily, and no vLLM tool-call parser for Granite 4.0 has
been verified here.

**Standalone:**

```bash
kubectl apply -f deploy/inference/vllm-gpu.yaml   # quality option openai/gpt-oss-20b
```

**Via Helm:**

```bash
helm upgrade --install avaloka deploy/helm/avaloka \
  --set localLLM.enabled=true \
  --set localLLM.engine=vllm \
  --set localLLM.model=openai/gpt-oss-20b \
  --set localLLM.servedModelName=gpt-oss-20b \
  --set inference.provider=local
```

- 120B: `--set localLLM.model=openai/gpt-oss-120b` (needs an 80GB GPU).
- vLLM serves gpt-oss tool calls only with `--enable-auto-tool-choice
  --tool-call-parser openai` (set in `vllm-gpu.yaml`). **Not verified:** nothing
  here was run on a GPU or through vLLM.
- The client-facing model id is `--served-model-name` (`gpt-oss-20b`), which is
  what `INFERENCE_LOCAL_MODEL_*` must equal — the chart sets both from
  `localLLM.servedModelName`.

## Cloud providers

Set `INFERENCE_PROVIDER` and the provider's credentials/model env. Common vars
(see `app/core/inference.py` and `.env.example` for the full list):

```bash
# OpenRouter
INFERENCE_PROVIDER=openrouter
OPENROUTER_API_KEY=...
INFERENCE_OPENROUTER_MODEL_LARGE=openai/gpt-oss-120b

# AWS Bedrock (creds via the standard AWS chain / IRSA)
INFERENCE_PROVIDER=bedrock
AWS_REGION=us-east-1
INFERENCE_BEDROCK_MODEL_LARGE=meta.llama3-1-70b-instruct-v1:0

# GCP Vertex AI (ADC / Workload Identity)
INFERENCE_PROVIDER=vertex
GOOGLE_CLOUD_PROJECT=my-project
INFERENCE_VERTEX_MODEL_LARGE=gemini-1.5-pro

# Azure OpenAI
INFERENCE_PROVIDER=azure
AZURE_OPENAI_ENDPOINT=https://my.openai.azure.com
AZURE_OPENAI_API_KEY=...
AZURE_OPENAI_DEPLOYMENT_LARGE=gpt-4o
```

Bedrock needs `langchain-aws`; Vertex needs `langchain-google-vertexai` (both in
`requirements.txt`, imported lazily so a Groq-only/local-only install skips them).

## Notes on tool-calling parity

The OpenAI-spec providers (`local`, `openai`, `openrouter`, `azure`) and `groq`
carry the planner's raw `tools=`/`tool_choice=` calls natively. Bedrock and
Vertex use their own tool schemas; they are best suited to the non-tool agents
or to models exposed through an OpenAI-spec gateway. For a fully local,
tool-driven planner, use the `local` (vLLM/Ollama) tier.
