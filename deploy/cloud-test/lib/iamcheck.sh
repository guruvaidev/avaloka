#!/usr/bin/env bash
# `run.sh iam-check`: what is the logged-in principal missing? Read-only and simulated:
# it creates and deletes nothing. Sourced by run.sh.
#
# AWS: asks IAM to simulate each statement of iam/aws-test-principal-policy.json against
# the caller (needs iam:SimulatePrincipalPolicy). When that is not allowed, it falls
# back to a handful of calls that cannot change anything (--dry-run, list, describe)
# and reports which are refused. The fallback is a spot check, not a proof.

POLICY_FILE="$HERE/iam/aws-test-principal-policy.json"
iam_missing=0

iam_note() { printf '%s\n' "$*" >&2; }

# A principal ARN usable as a simulation source (assumed-role ARNs become the role ARN).
iam_source_arn() {
  local arn
  arn="$(aws sts get-caller-identity --query Arn --output text)"
  case "$arn" in
    *:assumed-role/*)
      local acct role
      acct="$(printf '%s' "$arn" | cut -d: -f5)"
      role="$(printf '%s' "$arn" | cut -d/ -f2)"
      printf 'arn:aws:iam::%s:role/%s' "$acct" "$role"
      ;;
    *) printf '%s' "$arn" ;;
  esac
}

iam_simulate_statement() { # statement-json source-arn account region
  local st="$1" src="$2" acct="$3" region="$4" sid actions resources out
  sid="$(printf '%s' "$st" | jq -r .Sid)"
  # Wildcard actions cannot be simulated; they are covered by the fallback calls.
  actions="$(printf '%s' "$st" | jq -r '[.Action] | flatten | map(select(contains("*") | not)) | .[]')"
  [ -n "$actions" ] || { iam_note "  skip  $sid (wildcard actions only)"; return 0; }
  resources="$(printf '%s' "$st" | jq -r '[.Resource] | flatten | .[]' |
    sed -e "s/ACCOUNT/$acct/g" -e "s/REGION/$region/g" -e 's#avt-\*#avt-iamcheck#g' -e 's#/\*\*#/x#g' -e 's#/\*#/x#g')"
  # shellcheck disable=SC2086
  set -f # a bare * resource must not be globbed against the current directory
  out="$(aws iam simulate-principal-policy --policy-source-arn "$src" \
    --action-names $actions --resource-arns $resources \
    --context-entries \
    "ContextKeyName=aws:RequestedRegion,ContextKeyValues=$region,ContextKeyType=string" \
    "ContextKeyName=iam:PassedToService,ContextKeyValues=eks.amazonaws.com,ContextKeyType=string" \
    "ContextKeyName=iam:AWSServiceName,ContextKeyValues=eks.amazonaws.com,ContextKeyType=string" \
    --query 'EvaluationResults[?EvalDecision!=`allowed`].EvalActionName' --output text 2>&1)" || {
    printf 'SIMULATE-DENIED %s\n' "$out" >&2
    set +f
    return 2
  }
  set +f
  if [ -n "$out" ] && [ "$out" != None ]; then
    iam_missing=1
    printf '  MISSING  %s: %s\n' "$sid" "$out" >&2
  else
    iam_note "  ok       $sid"
  fi
}

iam_probe() { # description command...
  local desc="$1" out rc
  shift
  out="$("$@" 2>&1)"
  rc=$?
  if [ "$rc" = 0 ] || printf '%s' "$out" | grep -q 'DryRunOperation'; then
    iam_note "  ok       $desc"
  elif printf '%s' "$out" | grep -Eq 'UnauthorizedOperation|AccessDenied|not authorized'; then
    iam_missing=1
    iam_note "  MISSING  $desc"
  else
    iam_note "  unclear  $desc: $(printf '%s' "$out" | head -c 160)"
  fi
}

iam_check_eks() {
  local region="${REGION:-us-east-2}" acct src sim=0 st
  say "IAM check for EKS in $region (read-only; nothing is created)"
  if [ "$DRY_RUN" = 1 ]; then
    say "+ aws sts get-caller-identity"
    say "+ aws iam simulate-principal-policy ... (once per statement of $POLICY_FILE)"
    say "+ fallback spot checks: ec2 create-vpc --dry-run, eks list-clusters, iam list-roles, s3 list-buckets, budgets describe-budgets, logs describe-log-groups, tag get-resources"
    return 0
  fi
  load_cloud_creds
  need aws; need jq
  aws sts get-caller-identity >/dev/null 2>&1 || die "no AWS login. Run: ! aws sso login   (or export AWS_PROFILE)"
  acct="$(aws sts get-caller-identity --query Account --output text)"
  src="$(iam_source_arn)"
  say "Principal: $src"
  while IFS= read -r st; do
    iam_simulate_statement "$st" "$src" "$acct" "$region" || sim=$?
    [ "$sim" = 2 ] && break
  done < <(jq -c '.Statement[]' "$POLICY_FILE")
  if [ "$sim" = 2 ]; then
    say "Simulation is not allowed for this principal; falling back to harmless spot checks."
    iam_probe "ec2:CreateVpc (dry run)" aws ec2 create-vpc --region "$region" --cidr-block 10.99.0.0/16 --dry-run
    iam_probe "ec2:DescribeVpcs" aws ec2 describe-vpcs --region "$region" --max-items 1
    iam_probe "eks:ListClusters" aws eks list-clusters --region "$region"
    iam_probe "iam:ListRoles" aws iam list-roles --max-items 1
    iam_probe "iam:ListOpenIDConnectProviders" aws iam list-open-id-connect-providers
    iam_probe "s3:ListAllMyBuckets" aws s3api list-buckets
    iam_probe "budgets:ViewBudget" aws budgets describe-budgets --account-id "$acct" --region us-east-1 --max-results 1
    iam_probe "logs:DescribeLogGroups" aws logs describe-log-groups --region "$region" --limit 1
    iam_probe "tag:GetResources" aws resourcegroupstaggingapi get-resources --region "$region" --resources-per-page 1
    iam_probe "elasticloadbalancing:Describe*" aws elbv2 describe-load-balancers --region "$region" --page-size 1
  fi
  if [ "$iam_missing" = 0 ]; then
    say "No missing permission found. (Conditions on resource names and regions are only fully proven by a real run.)"
  else
    say "Permissions are missing: attach deploy/cloud-test/iam/aws-test-principal-policy.json (ACCOUNT and REGION filled in) to the test user."
    return 1
  fi
}

iam_check_aks() {
  say "IAM check for AKS (read-only)"
  if [ "$DRY_RUN" = 1 ]; then
    say "+ az account show; az role assignment list --assignee <caller>; az provider show -n <namespace> for each namespace"
    return 0
  fi
  need az
  az account show >/dev/null 2>&1 || die "no Azure login. Run: ! az login"
  local who ns state
  who="$(az account show --query user.name -o tsv)"
  say "Principal: $who"
  say "Roles at subscription scope:"
  az role assignment list --assignee "$who" --include-inherited --query '[].roleDefinitionName' -o tsv >&2 || iam_missing=1
  for ns in Microsoft.ContainerService Microsoft.Network Microsoft.Storage Microsoft.ManagedIdentity Microsoft.Consumption Microsoft.Compute; do
    state="$(az provider show -n "$ns" --query registrationState -o tsv 2>&1)"
    [ "$state" = Registered ] && iam_note "  ok       $ns registered" || { iam_missing=1; iam_note "  MISSING  $ns is '$state' (register it, or give the role */register/action)"; }
  done
  [ "$iam_missing" = 0 ]
}

iam_check() {
  set +e
  [ -n "$CLOUD" ] || die "--cloud eks|aks is required"
  case "$CLOUD" in
    eks) iam_check_eks ;;
    aks) iam_check_aks ;;
    *) die "--cloud must be eks or aks" ;;
  esac
}
