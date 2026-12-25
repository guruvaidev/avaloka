#!/usr/bin/env bash
# Independent teardown verification, sourced by run.sh.
#
# It does not trust Terraform. It asks the cloud, by this run's tag and by the exact
# identifiers Terraform recorded, whether anything is left, and it fails closed: a
# command that errors for any reason other than "not found" counts as a leftover,
# because "could not check" is not "clean".
#
# Read-only: this file never deletes anything. A leftover is reported with its id so
# a human removes it, which keeps "never delete what is not provably ours" simple.

SWEEP_DIRTY=0
NOT_FOUND_RE='NotFound|NoSuchEntity|NoSuchBucket|ResourceNotFoundException|ResourceGroupNotFound|could not be found|does not exist|not found|404'

leftover() {
  SWEEP_DIRTY=1
  printf 'LEFTOVER: %s\n' "$*" >&2
}

# expect_empty DESC CMD...: CMD prints a JSON array; anything in it is a leftover.
expect_empty() {
  local desc="$1" out rc
  shift
  printf 'check  %s\n' "$desc" >&2
  printf '+' >&2; printf ' %q' "$@" >&2; printf '\n' >&2
  if [ "$DRY_RUN" = 1 ]; then return 0; fi
  out="$("$@" 2>&1)"
  rc=$?
  if [ "$rc" -ne 0 ]; then
    if printf '%s' "$out" | grep -Eq "$NOT_FOUND_RE"; then return 0; fi
    leftover "$desc: could not verify ($out)"
    return 0
  fi
  if [ "$(printf '%s' "$out" | jq 'length' 2>/dev/null || echo bad)" != 0 ]; then
    leftover "$desc: $(printf '%s' "$out" | jq -c . 2>/dev/null || printf '%s' "$out")"
  fi
}

# expect_gone DESC CMD...: CMD must fail with a not-found error.
expect_gone() {
  local desc="$1" out rc
  shift
  printf 'check  %s\n' "$desc" >&2
  printf '+' >&2; printf ' %q' "$@" >&2; printf '\n' >&2
  if [ "$DRY_RUN" = 1 ]; then return 0; fi
  out="$("$@" 2>&1)"
  rc=$?
  if [ "$rc" -eq 0 ]; then
    leftover "$desc: still exists"
  elif ! printf '%s' "$out" | grep -Eq "$NOT_FOUND_RE"; then
    leftover "$desc: could not verify ($out)"
  fi
}

# expect_false DESC CMD...: CMD must print the word false (az group exists).
expect_false() {
  local desc="$1" out
  shift
  printf 'check  %s\n' "$desc" >&2
  printf '+' >&2; printf ' %q' "$@" >&2; printf '\n' >&2
  if [ "$DRY_RUN" = 1 ]; then return 0; fi
  out="$("$@" 2>&1)" || true
  [ "$(printf '%s' "$out" | tr -d '[:space:]')" = false ] || leftover "$desc: $out"
}

sweep_eks() {
  local r="$REGION" id="$RUN_ID" t="Key=avaloka-test,Values=$RUN_ID"
  local vpc="${VPC_ID:-}" acct="${ACCOUNT_ID:-}" oidc="${OIDC_ID:-}" sfx

  expect_empty "tagged resources, $r (tagging API)" \
    aws resourcegroupstaggingapi get-resources --region "$r" --tag-filters "$t" \
    --query 'ResourceTagMappingList[].ResourceARN' --output json
  if [ "$r" != us-east-1 ]; then
    expect_empty "tagged global resources (IAM; tagging API, us-east-1)" \
      aws resourcegroupstaggingapi get-resources --region us-east-1 --tag-filters "$t" \
      --query 'ResourceTagMappingList[].ResourceARN' --output json
  fi
  expect_empty "EBS volumes tagged with the run" \
    aws ec2 describe-volumes --region "$r" --filters "Name=tag:avaloka-test,Values=$id" \
    --query 'Volumes[].VolumeId' --output json
  expect_empty "EBS volumes the cluster provisioned (cluster ownership tag)" \
    aws ec2 describe-volumes --region "$r" --filters "Name=tag-key,Values=kubernetes.io/cluster/$id" \
    --query 'Volumes[].VolumeId' --output json
  expect_empty "Elastic IPs" \
    aws ec2 describe-addresses --region "$r" --filters "Name=tag:avaloka-test,Values=$id" \
    --query 'Addresses[].AllocationId' --output json
  expect_empty "NAT gateways (any state but deleted)" \
    aws ec2 describe-nat-gateways --region "$r" --filter "Name=tag:avaloka-test,Values=$id" \
    --query 'NatGateways[?State!=`deleted`].NatGatewayId' --output json
  expect_empty "VPCs tagged with the run" \
    aws ec2 describe-vpcs --region "$r" --filters "Name=tag:avaloka-test,Values=$id" \
    --query 'Vpcs[].VpcId' --output json
  if [ -z "$vpc" ] && [ "$DRY_RUN" = 0 ]; then
    # Apply may have died before the outputs were recorded: find the VPC by tag instead.
    vpc="$(aws ec2 describe-vpcs --region "$r" --filters "Name=tag:avaloka-test,Values=$id" \
      --query 'Vpcs[0].VpcId' --output text 2>/dev/null || true)"
    if [ "$vpc" = None ]; then vpc=""; fi
  fi
  if [ -n "$vpc" ] || [ "$DRY_RUN" = 1 ]; then
    vpc="${vpc:-<vpc-id>}"
    expect_empty "network interfaces left in the VPC" \
      aws ec2 describe-network-interfaces --region "$r" --filters "Name=vpc-id,Values=$vpc" \
      --query 'NetworkInterfaces[].NetworkInterfaceId' --output json
    expect_empty "security groups left in the VPC" \
      aws ec2 describe-security-groups --region "$r" --filters "Name=vpc-id,Values=$vpc" \
      --query 'SecurityGroups[].GroupId' --output json
    expect_empty "ALB/NLB left in the VPC" \
      aws elbv2 describe-load-balancers --region "$r" \
      --query "LoadBalancers[?VpcId=='$vpc'].LoadBalancerArn" --output json
    expect_empty "classic load balancers left in the VPC" \
      aws elb describe-load-balancers --region "$r" \
      --query "LoadBalancerDescriptions[?VPCId=='$vpc'].LoadBalancerName" --output json
  fi
  expect_gone "EKS cluster $id" aws eks describe-cluster --region "$r" --name "$id"
  expect_empty "log groups of the cluster (exact prefix)" \
    aws logs describe-log-groups --region "$r" --log-group-name-prefix "/aws/eks/$id/" \
    --query 'logGroups[].logGroupName' --output json
  for sfx in cluster node ebs-csi app; do
    expect_gone "IAM role $id-$sfx" aws iam get-role --role-name "$id-$sfx"
  done
  if [ -n "$oidc" ] || [ "$DRY_RUN" = 1 ]; then
    oidc="${oidc:-<oidc-id>}"
    expect_empty "IAM OIDC provider for the cluster" \
      aws iam list-open-id-connect-providers \
      --query "OpenIDConnectProviderList[?contains(Arn, '$oidc')].Arn" --output json
  else
    say "note: no OIDC issuer id was recorded; the IAM OIDC provider is covered by the tag sweep only"
  fi
  expect_gone "S3 bucket $id-files" aws s3api head-bucket --bucket "$id-files"
  if [ -z "$acct" ] && [ "$DRY_RUN" = 0 ]; then acct="$(aws sts get-caller-identity --query Account --output text)"; fi
  expect_gone "budget $id-budget" \
    aws budgets describe-budget --region us-east-1 --account-id "${acct:-<account-id>}" --budget-name "$id-budget"
}

sweep_aks() {
  local id="$RUN_ID" sub="${SUBSCRIPTION:-<subscription>}"
  local rg="${RESOURCE_GROUP:-$id-rg}" nrg="${NODE_RESOURCE_GROUP:-$id-nodes-rg}"

  expect_false "resource group $rg is gone" az group exists --subscription "$sub" --name "$rg"
  expect_false "node resource group $nrg is gone" az group exists --subscription "$sub" --name "$nrg"
  expect_empty "resources tagged with the run" \
    az resource list --subscription "$sub" --tag "avaloka-test=$id" --query '[].id' --output json
  expect_empty "resource groups tagged with the run" \
    az group list --subscription "$sub" --tag "avaloka-test=$id" --query '[].name' --output json
}

sweep() {
  SWEEP_DIRTY=0
  loud "SWEEP: asking the cloud what is left with avaloka-test=$RUN_ID"
  case "$CLOUD" in
    eks) sweep_eks ;;
    aks) sweep_aks ;;
  esac
  return "$SWEEP_DIRTY"
}

# status: every run's tagged resources on this account, including runs this machine
# has no state for (the way a leaked run is found).
list_tagged_any() {
  case "$CLOUD" in
    eks)
      run aws resourcegroupstaggingapi get-resources --region "${REGION:-us-east-1}" --tag-filters Key=avaloka-test \
        --query 'ResourceTagMappingList[].{arn:ResourceARN,run:Tags[?Key==`avaloka-test`]|[0].Value,expires:Tags[?Key==`avaloka-expires`]|[0].Value}' \
        --output table
      ;;
    aks)
      run az resource list --tag avaloka-test \
        --query '[].{id:id,run:tags."avaloka-test",expires:tags."avaloka-expires"}' --output table
      ;;
  esac
}
