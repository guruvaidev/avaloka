# Live test on AWS EKS and Azure AKS

A repeatable, cost-capped, fully reversible test of Avaloka on a real EKS cluster and a
real AKS cluster. Everything lives in `deploy/cloud-test/`:

| Path | What it is |
|---|---|
| `eks/`, `aks/` | Terraform for one dedicated, tagged, minimal cluster per cloud |
| `run.sh` | The only entry point: `estimate`, `up`, `test`, `all`, `down`, `status` |
| `lib/sweep.sh` | The independent, read-only teardown check by tag |
| `values/test-eks.yaml`, `values/test-aks.yaml` | Overlays on `values-eks.yaml` / `values-aks.yaml` |
| `iam/` | The least-privilege policy and role for the dedicated test principal |

## What it proves, and what it does not

It proves that the chart installs from the public images, that the API answers, that
Instant Analysis runs on a sample CSV, that a data-agent chat turn completes (when a model
key is available), and that a KubeRay cluster built from the chart's manifest runs a task.
On EKS the application reaches a real S3 bucket through IRSA; on AKS MLflow reaches Blob
through Workload Identity.

It does **not** cover, by design: the Gateway/ALB/ACM path (it needs a domain and a
certificate, so the overlays set `gateway.enabled: false` and the test reaches the API
through `kubectl port-forward`), DNS, a managed Supabase project, or GPU nodes.

### Findings to check on the first live run

Read from the chart and application code, not yet observed live:

1. **AKS dataset storage.** `values-aks.yaml` selects `storageBackend: azure` and describes
   Workload Identity, but the Azure dataset backend (`app/core/storage.py`) accepts only a
   container SAS token and the chart's ConfigMap renders no Azure account or container. On
   AKS the test therefore keeps datasets in the in-cluster object store and exercises Blob
   only through MLflow. Expect the `azure` backend itself to need a code change.
2. **AKS Workload Identity labels.** `podLabels` is applied to the API, model-server and
   MLflow pods but not to the Celery and LangGraph pods. Those pods get the annotated
   ServiceAccount but no injected token, so they cannot use Azure credentials.
3. **EKS network policy.** The chart's NetworkPolicies are only enforced if the VPC CNI is
   told to; the Terraform enables it. Without that the Ray ingress policy is silently ignored.

## What ships

The chart ships in the open-source release for users' own AWS and Azure accounts. The EKS
and AKS overlays (`values-eks.yaml`, `values-aks.yaml`) have not been run on a live cluster,
so **treat them as experimental until a full live run of this test passes**. This test does not cover the Gateway/ALB/ACM path, so that part stays
experimental even after a pass.

## Prerequisites

On the machine that runs the test:

- `terraform` 1.5 or newer, current build for the machine's architecture. Set `TERRAFORM="arch -arm64 /path/to/terraform"` if the default
  binary is not the right one.
- `aws` CLI v2 (EKS) or `az` CLI (AKS). The Azure CLI is required even though Terraform
  creates the cluster, because the teardown sweep asks Azure what is left.
- `kubectl`, `helm`, `jq`, `curl`, `python3`, `openssl`.
- Network egress to GHCR (public Avaloka images), the KubeRay Helm repository, the
  Terraform provider registry and `checkip.amazonaws.com` (`run.sh` asks it for your public
  address, so the Kubernetes API endpoint can admit only that one).

## Logging in

You log in yourself; credentials never enter the repository.

```text
! aws configure sso            # once, creates a profile
! aws sso login --profile avaloka-test
export AWS_PROFILE=avaloka-test

! az login
az account set --subscription <subscription-id>
```

If static AWS keys are unavoidable, put `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` (and
`AWS_SESSION_TOKEN` if temporary) only in `~/.config/avaloka/secrets.env`, mode 600, outside
the repository. `run.sh` reads only those four names from that file, only when they are
not already set, and never prints them. The same file may hold `OPENROUTER_API_KEY`, which
enables the data-agent chat check; without it that check is reported as `SKIP`, never as a
pass.

## The test principal

Do not run this as an administrator, and do not run it in an account that holds anything
you care about. Create a dedicated principal in a sandbox account and give it only what the
stack needs. `run.sh` prints the account or subscription it will act on and asks you to
confirm it (`--yes` skips the question, not the printout). The EC2 network permissions in
the policy are limited to the chosen region, not to a tag, so a dedicated account is the
real boundary.

For AWS, create an IAM user (for example `avaloka-cloud-test`) with no other policy than
`iam/aws-test-principal-policy.json`, and sign in as it with SSO or, failing that, static
keys kept as described above. It then holds exactly these permissions: create and delete the
VPC, subnets, internet gateway and route table, and launch templates, tags and network
interfaces, in the chosen region; EKS clusters, node groups, add-ons and access entries named
`avt-*`; IAM roles named `avt-*`, passed only to EKS and EC2, plus OIDC providers of EKS
clusters; the service-linked roles EKS and Spot need; S3 buckets named `avt-*`; budgets
named `avt-*`; and read-only describe/list calls for the sweep.

Check what is missing before spending anything. This only simulates or dry-runs:

```bash
./run.sh iam-check --cloud eks --region us-east-2
```

It asks IAM to simulate each statement of the policy against the logged-in principal (needs
`iam:SimulatePrincipalPolicy`); when that is refused it falls back to harmless dry-run and
list calls and prints which are denied. The fallback is a spot check, not proof.

- **AWS:** create an IAM role (assumed through SSO) or user with
  `deploy/cloud-test/iam/aws-test-principal-policy.json`, after replacing `ACCOUNT` and
  `REGION`. Every create/delete permission is scoped to names starting `avt-`, which is the
  prefix of every run id, or to the chosen region.
- **Azure:** create a custom role from `deploy/cloud-test/iam/azure-test-role.json` (replace
  `SUBSCRIPTION`), and assign it to a dedicated service principal or user at subscription
  scope. The role needs `roleAssignments/write` so Terraform can grant the blob role to the
  workload identity; that permission can be used to escalate, so prefer a role-assignment
  condition limiting it to *Storage Blob Data Contributor* if your tenant allows it.

These policies were written from the Terraform and have not been run live. If the first
`up` fails with an access-denied error, the failed action is in the cloud's audit log;
add it deliberately, do not widen to `*`.

## Cost

**These are list-price estimates written from memory; none was read from a price page.**
Check them before relying on them. Figures are upper bounds from
on-demand list prices, covering compute, disks, public IPv4
and load-balancer hours. Spot nodes make the real EKS figure lower. Check them against the
provider price pages before relying on them.

| Cloud | What runs | Upper bound per hour |
|---|---|---|
| EKS (default, `--nodes large`) | control plane $0.10 (fixed), 2 x 2 vCPU/8 GiB nodes, gp3 volumes, 2 public IPv4 | about $0.30 on-demand, about $0.19 expected with Spot |
| EKS (`--nodes xlarge`) | the same with 4 vCPU/16 GiB nodes | about $0.48 on-demand, about $0.26 with Spot |
| AKS | free control plane, 2 x `Standard_D4s_v5`, managed disks, standard LB + 1 IP | about $0.45 |

Typical run: provision about 15 minutes, install 20, smoke test 30, teardown 15, so about
1.5 hours. A full run on both clouds therefore costs roughly $1 to $1.5, and at a 3-hour cap
on each at most about $2.3 on the on-demand bound. `run.sh` refuses to start when
`--max-hours` times the hourly bound exceeds `--max-usd`, and has hard ceilings of 8 hours
and $20 per run.

The other costs are negligible at this scale: the budget alarms are free, S3 and Blob hold
a few megabytes, and image pulls are inbound data.

## Why these defaults (EKS)

- **Region `us-east-2` (Ohio).** Its list prices match `us-east-1` for the services used
  here and it has deep Spot capacity. Region is a variable (`--region`) if you need another.
- **No NAT gateway.** A NAT gateway is billed per hour plus per GB. Nodes sit in public
  subnets with public addresses, but no security group admits anything from the internet,
  so they can pull images and reach the cloud APIs without one. A single NAT would only be
  justified if pods had to be unreachable *and* needed egress; the test needs neither.
- **One AZ for the workers.** EKS requires subnets in two zones for the control plane, but
  the nodes and their EBS volumes share one, which also avoids cross-zone data charges.
- **2 vCPU / 8 GiB nodes.** The chart's pod requests with the test overlay total about
  1.5 vCPU and 2.4 GiB, and about 5 GiB with a Ray head and a worker. Limits are far
  higher, and the models the API and LangGraph load are the real memory use, so 16 GiB
  across two nodes is expected to fit but is not proven; use `--nodes xlarge` if a pod is
  OOM-killed.
- **No log groups.** Control-plane logging is off, so there is nothing to set retention on
  or to leak. The bucket expires its objects after one day. Volumes are gp3.
- **No load balancer.** The Gateway is off and the test reaches the API with a port-forward.

## Running it

```bash
cd deploy/cloud-test

# 1. See the cost and the exact commands. Creates nothing.
./run.sh estimate --cloud eks --max-hours 3 --max-usd 5
./run.sh all --cloud eks --region us-east-2 --alert-email you@example.com \
  --max-hours 3 --max-usd 5 --dry-run

# 2. The real run: create, install, smoke test, then verified teardown.
./run.sh all --cloud eks --region us-east-2 --alert-email you@example.com --max-hours 3 --max-usd 5
./run.sh all --cloud aks --location eastus  --alert-email you@example.com --max-hours 3 --max-usd 5

# Step by step, if you want to look around in between:
./run.sh up   ...                 # leaves the cluster running; prints the run id
./run.sh test --run-id avt-...    # smoke test, then teardown (add --keep to stay up)
./run.sh down --run-id avt-...    # verified teardown only
./run.sh status [--run-id avt-... --cloud eks]
```

`--max-hours` and `--max-usd` are mandatory. `--max-hours` is enforced: a watchdog tears
the run down when it expires, and `test` refuses to run on a run past its cap. The run
state (kubeconfig, Terraform state, generated values) lives under
`~/.local/state/avaloka/cloud-test-runs/<run-id>/` (or `$AVALOKA_CLOUD_TEST_HOME`), mode 700, never inside the repository.

Exit codes: `0` success; `2` refused (bad or missing caps, region, login); `3` **the
teardown sweep found something left**; any other non-zero is a failed smoke check or
setup step (teardown still ran).

## Safety properties

- **Everything is tagged.** Each resource carries `avaloka-test=<run-id>`,
  `avaloka-expires=<stamp>` and `avaloka-managed=terraform`. EBS volumes the cluster creates
  on its own get the tags through the CSI driver's `extraVolumeTags`; Azure disks through
  a tagged StorageClass.
- **Private by default.** No security group or NSG rule opens anything to the internet,
  there is no SSH key or SSH ingress, and the Kubernetes API endpoint admits only the
  caller's own address (`/32`, never `0.0.0.0/0`; validated by Terraform).
- **A dedicated network and resource group** per run, so nothing is shared with other work.
- **A budget alarm** per run as a backstop. Budgets lag real spend by hours, so they are
  not the control; the caps and the watchdog are.
- **Teardown acts only on tagged resources.** It deletes through `terraform destroy` of
  the stack this run created, plus objects inside the run's own cluster. The independent
  sweep is read-only and never deletes by name pattern.
- **Fail closed.** A sweep command that errors for any reason other than "not found" counts
  as a leftover. A cloud that cannot be asked is not a clean cloud.

## Teardown proof checklist

`run.sh` prints `TEARDOWN VERIFIED` only when every check below passes. After a run, confirm
once by hand in the console that nothing is left, filtering on the tag `avaloka-test` with
the run id.

AWS (EKS):

- [ ] Resource Groups Tagging API returns nothing for the run id, in the run region and in
      `us-east-1` (where global IAM resources are listed)
- [ ] No EBS volumes (by run tag or by the cluster ownership tag), Elastic IPs, NAT gateways
- [ ] No VPC with the tag; no network interfaces, security groups or load balancers
      (ALB/NLB/classic) left in the recorded VPC
- [ ] EKS cluster, the four IAM roles `<run-id>-cluster|node|ebs-csi|app`, the cluster's
      OIDC provider, the bucket `<run-id>-files` and the budget `<run-id>-budget` are gone
- [ ] No CloudWatch log group under `/aws/eks/<run-id>/`

Azure (AKS):

- [ ] Resource groups `<run-id>-rg` and `<run-id>-nodes-rg` do not exist
- [ ] `az resource list --tag avaloka-test=<run-id>` is empty
- [ ] No resource group carries the tag
- [ ] The budget (scoped to the resource group) went with it

`run.sh status --cloud eks|aks` (no run id) lists every tagged resource in the account with
its expiry, which is how a run that crashed before writing local state is found.

If a teardown reports leftovers, it lists them with their ids and exits `3`. Delete those
in the console (the tag shows they are the run's), then run `./run.sh down --run-id ...
--cloud ... --region ...` again until it reports `VERIFIED`. When the local state is gone,
`down` still sweeps by tag if you pass `--cloud` and `--region`/`--location`.

## Known traps

EKS:

- **The EBS CSI driver is required.** Without the add-on every PersistentVolumeClaim stays
  Pending. The add-on needs its own IRSA role, which needs the cluster's OIDC provider.
- **Restricted API endpoint needs the private endpoint too.** If only the public endpoint
  is enabled and limited to one address, the nodes (which reach it from their own
  addresses) are locked out and never join. The Terraform keeps both on.
- **The default `gp2` class uses the legacy in-tree provisioner.** The overlay selects a
  `gp3` class backed by the CSI driver.
- **The AWS Load Balancer Controller is not installed.** It is only needed for the
  Gateway/ALB path, which this test skips. Any LoadBalancer Service or Ingress a later
  test adds creates an ELB that outlives the cluster and blocks VPC deletion; the teardown
  deletes in-cluster services first and the sweep checks the VPC for stragglers.
- **Spot capacity.** Nodes are Spot with four instance types; a reclaim mid-run fails a
  check. Use `--on-demand` for a clean result at a few cents more.
- **S3 bucket names are global.** The run id keeps them unique; `force_destroy` empties the
  bucket on teardown.

AKS:

- **The node resource group is created by AKS**, not Terraform. It is named explicitly
  (`<run-id>-nodes-rg`) so the sweep can assert that exact group is gone; AKS deletes it
  with the cluster.
- **Spot node pools are tainted.** Avaloka's pods carry no toleration, so a Spot user pool
  would sit idle. It is off by default (`user_pool_spot`).
- **The resource group refuses to be deleted if anything unexpected is in it.** That is
  deliberate (`prevent_deletion_if_contains_resources`): a failed destroy is a prompt to
  look, not a reason to force.
- **Provider registration.** A subscription that has never used AKS may need
  `Microsoft.ContainerService`, `Microsoft.Network`, `Microsoft.Storage`,
  `Microsoft.ManagedIdentity` and `Microsoft.Consumption` registered; the role allows it.
- **Cilium network policy and overlay networking** are on so the chart's NetworkPolicies are
  enforced. Quota for 2 x 4 vCPU in the chosen region is assumed.

Both:

- **Helm 4 and `--wait`.** `--wait` fails on Pending PVCs of components a given overlay
  disables, so the install does not use it and checks each Deployment's rollout instead.
- **KubeRay CRDs** are applied server-side before the operator chart is installed with
  `--skip-crds`; installing the CRDs through Helm can time out on a loaded API server.
- **Without a Supabase project** the ML job store is per process, so the multi-step
  training chain that needs it is not exercised. The smoke test stays within what works
  without it.
- **The mission step costs a few cents** of model usage when a key is present.

## Cloud model providers

`app/core/inference.py` already has adapters for Bedrock (`ChatBedrockConverse`), Vertex AI
(`ChatVertexAI`) and Azure OpenAI (`AzureChatOpenAI`), selected by `INFERENCE_PROVIDER`. What
is missing for each to work on its home cloud:

- **AWS Bedrock:** the `langchain-aws` package is not in the published images (it lives in
  `requirements-cloud-llm.txt`, built on top of the API image); the IAM role would need
  `bedrock:InvokeModel` and the chosen models enabled in the account; the default model ids
  are Llama 3.1 and the forced-tool-call spelling for Bedrock has not been measured.
- **Azure OpenAI / AI Foundry:** the adapter takes an endpoint, an API key and a deployment
  name from the environment only. Using Workload Identity (no key) would need an adapter
  change, and `tool_choice` portability on Azure has not been measured.
- **GCP Vertex:** `langchain-google-vertexai` cannot be installed alongside the base
  requirements (it pins `google-cloud-storage<3`), so it is also an add-on image.

This test does not exercise any of them; none is implemented here.

## Re-running

Every run gets a fresh id, network, bucket and cluster; nothing is reused, so runs cannot
collide and a failed one never poisons the next. Nothing in `deploy/cloud-test` changes
the application chart.
