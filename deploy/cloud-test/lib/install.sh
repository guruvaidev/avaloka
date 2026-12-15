#!/usr/bin/env bash
# Cluster connection and Avaloka install, sourced by run.sh.

KUBERAY_VERSION="${KUBERAY_OPERATOR_VERSION:-1.6.2}"
KUBERAY_REPO="https://ray-project.github.io/kuberay-helm/"
VALUES_DIR="$HERE/values"

record_outputs() {
  if [ "$DRY_RUN" = 1 ]; then
    say "+ record terraform outputs (cluster, vpc/resource group, role or identity, bucket) in run.env"
    return 0
  fi
  case "$CLOUD" in
    eks)
      save_env CLUSTER "$(tf_out cluster_name)"
      save_env VPC_ID "$(tf_out vpc_id)"
      save_env APP_ROLE_ARN "$(tf_out app_role_arn)"
      save_env BUCKET "$(tf_out bucket)"
      save_env ACCOUNT_ID "$(tf_out account_id)"
      save_env OIDC_ID "$(tf_out oidc_issuer | sed 's#.*/##')"
      ;;
    aks)
      save_env CLUSTER "$(tf_out cluster_name)"
      save_env RESOURCE_GROUP "$(tf_out resource_group)"
      save_env NODE_RESOURCE_GROUP "$(tf_out node_resource_group)"
      save_env APP_CLIENT_ID "$(tf_out app_client_id)"
      save_env STORAGE_ACCOUNT "$(tf_out storage_account)"
      ;;
  esac
  # shellcheck disable=SC1091
  . "$RUN_DIR/run.env"
}

connect_cluster() {
  export KUBECONFIG="$RUN_DIR/kubeconfig"
  case "$CLOUD" in
    eks)
      run aws eks update-kubeconfig --name "${CLUSTER:-$RUN_ID}" --region "$REGION" --kubeconfig "$KUBECONFIG"
      ;;
    aks)
      if [ "$DRY_RUN" = 1 ]; then
        say "+ terraform output -raw kube_config > $KUBECONFIG   (mode 600; never inside the repo)"
      else
        (umask 077; tf_out kube_config >"$KUBECONFIG")
      fi
      ;;
  esac
}

install_stack() {
  load_model_key
  run kubectl wait --for=condition=Ready node --all --timeout=900s
  install_storage_class
  install_kuberay
  write_values
  # The KubeRay install above created the namespace.
  # No --wait: Helm 4 --wait fails on Pending PVCs for components that are disabled in
  # a given overlay. Readiness is checked per workload below.
  run helm upgrade --install avaloka "$CHART" --namespace "$NS" \
    -f "$CHART/values/values-$CLOUD.yaml" \
    -f "$VALUES_DIR/test-$CLOUD.yaml" \
    -f "$RUN_DIR/dynamic-values.json" \
    -f "$RUN_DIR/secret-values.yaml" \
    --set-string "image.tag=$IMAGE_TAG" --timeout 10m
  local d
  for d in avaloka avaloka-langgraph; do
    run kubectl -n "$NS" rollout status "deploy/$d" --timeout=900s
  done
}

install_storage_class() {
  case "$CLOUD" in
    eks)
      say "+ apply StorageClass gp3 (ebs.csi.aws.com)"
      if [ "$DRY_RUN" = 0 ]; then
        kubectl apply -f - <<'EOF'
apiVersion: storage.k8s.io/v1
kind: StorageClass
metadata:
  name: gp3
provisioner: ebs.csi.aws.com
parameters:
  type: gp3
reclaimPolicy: Delete
volumeBindingMode: WaitForFirstConsumer
EOF
      fi
      ;;
    aks)
      say "+ apply StorageClass managed-csi-tagged (tags every disk with the run tag)"
      if [ "$DRY_RUN" = 0 ]; then
        kubectl apply -f - <<EOF
apiVersion: storage.k8s.io/v1
kind: StorageClass
metadata:
  name: managed-csi-tagged
provisioner: disk.csi.azure.com
parameters:
  skuName: StandardSSD_LRS
  tags: avaloka-test=$RUN_ID,avaloka-expires=$EXPIRES
reclaimPolicy: Delete
volumeBindingMode: WaitForFirstConsumer
EOF
      fi
      ;;
  esac
}

install_kuberay() {
  run helm repo add kuberay "$KUBERAY_REPO"
  run helm repo update kuberay
  say "+ helm show crds kuberay/kuberay-operator --version $KUBERAY_VERSION | kubectl apply --server-side --force-conflicts -f -"
  if [ "$DRY_RUN" = 0 ]; then
    helm show crds kuberay/kuberay-operator --version "$KUBERAY_VERSION" | kubectl apply --server-side --force-conflicts -f -
  fi
  run helm upgrade --install kuberay-operator kuberay/kuberay-operator --version "$KUBERAY_VERSION" \
    --namespace "$NS" --create-namespace --skip-crds --wait --timeout 5m
}

# Dynamic values hold nothing secret. Secret values go in a separate mode-600 file so
# no key ever appears on a command line, in `ps`, or in --dry-run output.
write_values() {
  if [ "$DRY_RUN" = 1 ]; then
    say "+ write $RUN_DIR/dynamic-values.json (role/identity, bucket, region) and $RUN_DIR/secret-values.yaml (mode 600; JWT secret, optional model key)"
    return 0
  fi
  case "$CLOUD" in
    eks)
      jq -n --arg role "$APP_ROLE_ARN" --arg b "$BUCKET" --arg reg "$REGION" '{
        serviceAccount: {annotations: {"eks.amazonaws.com/role-arn": $role}},
        celery: {serviceAccount: {annotations: {"eks.amazonaws.com/role-arn": $role}}},
        config: {s3Bucket: $b, awsRegion: $reg},
        mlflow: {artifactsDestination: ("s3://" + $b + "/mlflow-artifacts")}
      }' >"$RUN_DIR/dynamic-values.json"
      ;;
    aks)
      jq -n --arg cid "$APP_CLIENT_ID" --arg sa "$STORAGE_ACCOUNT" '{
        serviceAccount: {annotations: {"azure.workload.identity/client-id": $cid}},
        celery: {serviceAccount: {annotations: {"azure.workload.identity/client-id": $cid}}},
        mlflow: {artifactsDestination: ("wasbs://avaloka@" + $sa + ".blob.core.windows.net/mlflow-artifacts")}
      }' >"$RUN_DIR/dynamic-values.json"
      ;;
  esac
  (
    umask 077
    local jwt
    jwt="$(openssl rand -base64 48 | tr -d '\n')"
    printf '%s' "$jwt" >"$RUN_DIR/jwt.secret"
    {
      printf 'secrets:\n  jwtSecret: "%s"\n' "$jwt"
      if [ -n "$OPENROUTER_KEY" ]; then printf '  openrouterKey: "%s"\n' "$OPENROUTER_KEY"; fi
    } >"$RUN_DIR/secret-values.yaml"
  )
}

# Remove what the cluster created on its own before Terraform deletes the cluster:
# volumes from PVCs and load balancers from Services outlive a deleted cluster and keep
# billing (and block VPC deletion). This only touches objects inside the run's own
# cluster; the cloud-side sweep afterwards is what proves nothing leaked.
uninstall_workloads() {
  if [ "$DRY_RUN" = 0 ]; then
    [ -f "$RUN_DIR/kubeconfig" ] || { say "no kubeconfig: nothing to uninstall in-cluster"; return 0; }
    export KUBECONFIG="$RUN_DIR/kubeconfig"
    kubectl get ns --request-timeout=20s >/dev/null 2>&1 || { say "cluster unreachable: skipping in-cluster cleanup"; return 0; }
  else
    export KUBECONFIG="$RUN_DIR/kubeconfig"
  fi
  run helm uninstall avaloka --namespace "$NS" --wait --timeout 5m
  run kubectl delete raycluster --all --namespace "$NS" --ignore-not-found --timeout=180s
  run kubectl delete pvc --all --namespace "$NS" --ignore-not-found --timeout=300s
  run kubectl delete service --all-namespaces --field-selector spec.type=LoadBalancer --ignore-not-found
  run kubectl delete namespace "$NS" --ignore-not-found --timeout=300s
  if [ "$DRY_RUN" = 0 ]; then
    local i
    for i in 1 2 3 4 5 6 7 8 9 10 11 12; do
      [ -z "$(kubectl get pv -o name 2>/dev/null)" ] && break
      sleep 15
    done
  else
    say "+ wait until 'kubectl get pv' is empty (up to 3 min)"
  fi
}
