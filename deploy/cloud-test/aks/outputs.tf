output "cluster_name" {
  value = azurerm_kubernetes_cluster.this.name
}

output "resource_group" {
  value = azurerm_resource_group.this.name
}

output "node_resource_group" {
  value = azurerm_kubernetes_cluster.this.node_resource_group
}

output "subscription_id" {
  value = data.azurerm_client_config.current.subscription_id
}

output "app_client_id" {
  value = azurerm_user_assigned_identity.app.client_id
}

output "storage_account" {
  value = azurerm_storage_account.files.name
}

output "kube_config" {
  description = "Admin kubeconfig. Written to the run's state directory (mode 600), never to the repo."
  value       = azurerm_kubernetes_cluster.this.kube_config_raw
  sensitive   = true
}
