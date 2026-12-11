# Security Policy

## Supported Versions

Avaloka is under active development. Security fixes are applied to the current
release line and published on `main`; the previous public line, 1.0.x, also
receives security fixes. Nothing older is maintained.

| Version | Supported |
| ------- | --------- |
| 2.0.x (`main`, current) | ✅ |
| 1.0.x | ✅ security fixes only |
| < 1.0 (untagged builds of `main`) | ❌ |

## Advisories

### ChromaDB: no fixed release

**Open.** ChromaDB 1.5.9 is the latest release, and the advisories below list it
as affected with no fixed version. Avaloka does not pin ChromaDB
(`requirements.txt`), so an install takes 1.5.9 today.

| Advisory | Severity | What it allows |
| -------- | -------- | -------------- |
| GHSA-f4j7-r4q5-qw2c (CVE-2026-45829) | Critical | Code execution on a ChromaDB server without authentication |
| GHSA-36p7-vc44-83pf (CVE-2026-45833) | Critical | Code execution on the server by an authenticated user who may update a collection |
| GHSA-2wm9-hf6c-p5cr (CVE-2026-45830) | High | Any authenticated user can read, change or delete any tenant's data |
| GHSA-xph7-9rjv-w5fr (CVE-2026-45831) | High | The RBAC provider does not check which tenant, database or collection a permission covers |

**Where ChromaDB runs as a server in this repository:**

- **Helm chart, by default** (`chroma.enabled: true`): a StatefulSet running
  ChromaDB 1.5.9, pinned by digest, behind a `ClusterIP` Service on port 8000,
  with no authentication. The chart ships a NetworkPolicy that admits only this
  release's API and LangGraph pods to that port (plus any peer you add under
  `chroma.extraIngressFrom`).
- **`deploy/compose/docker-compose.staging.yml`** runs the same image and
  publishes port 8000 on the host's loopback address only.

We have not tested whether the server image can be exploited through these
advisories. Treat it as affected. Neither the NetworkPolicy nor the pinned
image fixes any of them; they only limit who can reach the server.

**What the NetworkPolicy does not do:**

- It is enforced by the cluster's network plugin. On a plugin that does not
  enforce NetworkPolicy it changes nothing, and any pod that can reach the
  Service can call the API. Check yours.
- The admitted pods can still call the whole API, and so can any code running
  inside them, including generated code that Avaloka executes inside one of
  those pods.
- It admits by pod label, so anyone who may create pods in the release's
  namespace can create one that is admitted.
- It restricts traffic into ChromaDB only. A compromised ChromaDB pod can still
  open connections to other things.
- Other policies in the namespace add to it: one that admits more sources to the
  ChromaDB pod widens access.
- `kubectl port-forward` and processes on the node are not blocked by it.

**Without a server** (`CHROMA_HOST` unset, as in a local install or the web
quickstart) ChromaDB runs inside the Avaloka process. The advisories describe
the server API. We have not audited the embedded library beyond that.

**To reduce the risk:**

1. If you do not need a shared store, install the chart with
   `--set chroma.enabled=false` and leave `chroma.externalHost` empty. No server
   is deployed, `CHROMA_HOST` is not set, and each pod keeps its own embedded
   store.
2. If you keep the server, run a network plugin that enforces NetworkPolicy,
   add as few `chroma.extraIngressFrom` peers as you can, and never expose port
   8000 outside the cluster. For a server you run yourself
   (`chroma.externalHost`), the chart adds no policy: restrict it there.
3. With the staging compose file, remember that every user and process on that
   host can reach the port. Do not widen the loopback binding.

**Upgrading:** `helm upgrade --reuse-values` keeps the image your release
already has, such as `chromadb/chroma:latest`; the NetworkPolicy is added
either way. Use `--reset-then-reuse-values`, or set `chroma.image`, to take the
pin. A client of your own that reached this ChromaDB from another pod is now
blocked until you add it to `chroma.extraIngressFrom`. An API or LangGraph pod
that starts while ChromaDB is restarting logs `Failed to bootstrap ChromaDB`
and keeps that memory layer inside its own process; once ChromaDB is Ready,
restart those two Deployments.

The staging compose file does not keep ChromaDB data across a re-created
container: it mounts `/chroma/chroma`, and the server writes to `/data`. Copy
`/data` out of the running container first if you need it.

### 2026-11: The /execute service ran code without authentication

**Affected:** every build of `main` published from 2026-09-15 until 1.0.0, and the images built from them. Those builds carried no release tag and report their version as `1.6.0`. **1.0.0 is not affected.**
**Fixed in:** 1.0.0. The service is replaced; see **What changed** below.

`app/infra/python_app` ran `exec()` on the body of every request it received,
with no authentication. It was exposed through a Service of
`type: LoadBalancer`, and its pod had the namespace's default service-account
token mounted. Anyone who could reach the load balancer could run code in that
pod and use the token with the default service account's permissions.

**When it was deployed:** the infrastructure path built and deployed it when a
chat message matched `deploy`, `aws`, `gcp` or `kubernetes`, and `docker`,
`gcloud` and `kubectl` were available to the server.

**What changed:** `app/infra/python_app` is removed. `/execute` is now served
by `executeService` in the Helm chart, which is off by default. It is
`ClusterIP` only, with a NetworkPolicy that admits only the API, LangGraph and
Celery pods. Every request needs `EXECUTE_SERVICE_TOKEN`. The pod runs
hardened, without a service-account token, and each request runs in a child
process with a scrubbed environment and time and memory limits. A chat message
that names a cloud no longer provisions anything: provisioning needs an
explicit request and a confirmation.

**How to check:** in each namespace Avaloka ran in,

```bash
kubectl get deploy infra-agent
kubectl get svc infra-agent-service
kubectl get configmap infra-agent-config
```

and look in your registry for the image `gcr.io/<project>/infra-agent-python-app`.

**What you need to do:**

1. Upgrade to a build that carries the fix (see **Fixed in** above).
2. Delete those resources and the image:
   `kubectl delete deploy infra-agent`, `kubectl delete svc infra-agent-service`,
   `kubectl delete configmap infra-agent-config`.
3. Treat everything the namespace's default service account could reach as
   exposed, and rotate it: its token, and every secret or credential it could
   read.
4. Review the load balancer's logs for requests to `/execute` since the service
   was created.

Questions about this advisory: **support@avaloka.ai**.

### 2026-10: MCP server onboarding and admin routes were unauthenticated

**Affected:** every build of `main` before the sync of 2026-10-29, and the
images built from it. Those builds carried no release tag and report their version as `1.6.0`, as do later builds of `main` up to 1.0.0, so go by the date, not the number. **1.0.0 is not affected.**
**Fixed in:** 1.0.0, the first tagged release, and `main` from 2026-10-29.

The MCP server (port 8010 in the Helm chart) served its customer-onboarding
routes (`/customers/*`) and its admin routes (`/admin/customers`, `/connect`,
`/connections`) without authentication. Anyone who could reach the MCP server
could list the registered database connections, read their stored
credentials, and replace a connection's configuration.

**What changed:** these routes now require either the customer's own API key or
the Avaloka API's service token (`MCP_SERVICE_TOKEN`), and each caller sees
only the connections it owns. A deleted connection's key stops working
immediately.

**What you need to do:**

1. Upgrade to the current `main`.
2. Set `MCP_SERVICE_TOKEN` to the same random value on the API and on the MCP
   server (`openssl rand -hex 32`; the Helm value is `secrets.mcpServiceToken`).
   If it is unset, no credentials are released and database-to-database
   transfers stop working.
3. **Rotate the database credentials** stored in your MCP server. Treat them as
   exposed if the server was ever reachable from an untrusted network.
4. Keep the MCP server off untrusted networks. Registering a connection makes
   the server connect to the address it is given.

## Reporting a Vulnerability

**Please do not report security vulnerabilities through public issues, pull
requests, or discussion threads.**

Instead, report them privately by email to **security@avaloka.ai**. If you use
encryption, request our PGP key in your first message and we will provide it.

Please include as much of the following as you can:

- The type of issue (e.g. remote code execution, credential exposure, SSRF,
  injection, privilege escalation, path traversal).
- The affected component and file path(s) — for example a specific agent under
  `app/agents/`, an API route in `app/api/server.py`, or a deployment manifest
  under `deploy/`.
- Step-by-step instructions to reproduce, including any configuration or
  environment variables required.
- Proof-of-concept or exploit code, if available.
- The impact, and how an attacker might exploit it.

You will receive an acknowledgement within **3 business days**. We aim to
provide an initial assessment within **10 business days** and to agree a
coordinated disclosure timeline with you from there.

## Scope and Sensitive Areas

Avaloka generates and executes code, provisions cloud infrastructure, and
handles credentials. The following areas are especially security-relevant and
are prioritized for reports:

- **Generated-code execution** — the Coder and Execution agents produce Python
  that is executed locally, in Kubernetes Jobs, or on Ray. Sandbox escapes,
  arbitrary file access, and injection into generated code are in scope.
- **Credential handling** — Groq/LLM keys, cloud service-account JSON, database
  credentials, and the JWT signing secret. Leakage into logs, artifacts, error
  messages, or persisted assets is in scope.
- **Multi-tenant isolation** — the MCP server (`app/mcp_server/`) and the
  session/thread model in `app/api/server.py`. Cross-tenant data access is in
  scope.
- **Cluster/RBAC** — the Helm charts and provider abstraction under `deploy/`
  and `app/infra/`. Over-broad RBAC, privileged pods, or secrets rendered into
  plaintext manifests are in scope.
- **Supply chain** — pinned dependencies in `requirements.txt` and base images
  in `deploy/docker/`.

## Operator Guidance

If you deploy Avaloka, you are responsible for the security of your environment.
At minimum:

- **Never commit secrets.** Provide `GROQ_API_KEY_*`, cloud credentials, and
  `JWT_SECRET` at deploy time via Kubernetes Secrets or a secrets manager, not in
  values files or `.env` files that reach version control. `.env` is
  `.gitignore`d — keep it that way.
- **Treat generated code as untrusted.** Run execution workloads with the least
  privilege necessary; do not grant the execution namespace access to
  credentials it does not need.
- **Scope RBAC narrowly.** The service account only needs the Ray/Job verbs the
  workload uses.
- **Do not expose the API or Ray dashboard to the public internet** without an
  authenticating proxy. The Ray dashboard has no authentication of its own.
- **Set `MCP_SERVICE_TOKEN`** on the API and the MCP server, and keep the MCP
  server on a private network. See the 2026-10 advisory above.

## Disclosure

We follow coordinated disclosure. We will credit reporters who wish to be
acknowledged once a fix is released, unless you prefer to remain anonymous.
