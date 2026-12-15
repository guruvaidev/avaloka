data "azurerm_client_config" "current" {}

locals {
  name = var.run_id

  tags = {
    "avaloka-test"    = var.run_id
    "avaloka-expires" = var.expires_at
    "avaloka-managed" = "terraform"
  }

  # Storage account names: 3-24 chars, lowercase letters and digits only.
  storage_name = substr(replace("${var.run_id}files", "-", ""), 0, 24)
}

# A dedicated resource group holds everything the run creates, so the verified
# teardown can also assert the group itself is gone.
resource "azurerm_resource_group" "this" {
  name     = "${local.name}-rg"
  location = var.location

  tags = local.tags
}

resource "azurerm_virtual_network" "this" {
  name                = "${local.name}-vnet"
  location            = azurerm_resource_group.this.location
  resource_group_name = azurerm_resource_group.this.name
  address_space       = ["10.52.0.0/16"]

  tags = local.tags
}

resource "azurerm_subnet" "nodes" {
  name                 = "nodes"
  resource_group_name  = azurerm_resource_group.this.name
  virtual_network_name = azurerm_virtual_network.this.name
  address_prefixes     = ["10.52.0.0/20"]
}

# No network security group rule opens anything to the internet: nodes have no
# public addresses and there is no SSH key on them.
resource "azurerm_network_security_group" "nodes" {
  name                = "${local.name}-nsg"
  location            = azurerm_resource_group.this.location
  resource_group_name = azurerm_resource_group.this.name

  tags = local.tags
}

resource "azurerm_subnet_network_security_group_association" "nodes" {
  subnet_id                 = azurerm_subnet.nodes.id
  network_security_group_id = azurerm_network_security_group.nodes.id
}

resource "azurerm_kubernetes_cluster" "this" {
  name                = local.name
  location            = azurerm_resource_group.this.location
  resource_group_name = azurerm_resource_group.this.name
  dns_prefix          = local.name
  kubernetes_version  = var.kubernetes_version
  sku_tier            = "Free"

  # Named explicitly (AKS would invent MC_<rg>_<name>_<region>) so the teardown
  # sweep can assert this exact group is gone. AKS creates it and deletes it with
  # the cluster; Terraform does not manage it.
  node_resource_group = "${local.name}-nodes-rg"

  oidc_issuer_enabled       = true
  workload_identity_enabled = true

  # The API server admits only the caller's /32.
  api_server_access_profile {
    authorized_ip_ranges = [var.caller_cidr]
  }

  default_node_pool {
    name                 = "system"
    vm_size              = var.node_vm_size
    node_count           = 1
    vnet_subnet_id       = azurerm_subnet.nodes.id
    os_disk_size_gb      = var.node_disk_gib
    auto_scaling_enabled = false
    tags                 = local.tags
  }

  identity {
    type = "SystemAssigned"
  }

  network_profile {
    network_plugin      = "azure"
    network_plugin_mode = "overlay"
    network_policy      = "cilium"
    network_data_plane  = "cilium"
    service_cidr        = "10.60.0.0/16"
    dns_service_ip      = "10.60.0.10"
    pod_cidr            = "10.244.0.0/16"
  }

  tags = local.tags

  depends_on = [azurerm_subnet_network_security_group_association.nodes]
}

resource "azurerm_kubernetes_cluster_node_pool" "user" {
  name                  = "user"
  kubernetes_cluster_id = azurerm_kubernetes_cluster.this.id
  vm_size               = var.node_vm_size
  node_count            = 1
  vnet_subnet_id        = azurerm_subnet.nodes.id
  os_disk_size_gb       = var.node_disk_gib
  mode                  = "User"

  priority        = var.user_pool_spot ? "Spot" : "Regular"
  eviction_policy = var.user_pool_spot ? "Delete" : null
  spot_max_price  = var.user_pool_spot ? -1 : null

  tags = local.tags
}

# --------------------------------------------------------------------------- #
# Application storage: Blob, reached through Azure AD Workload Identity as
# values-aks.yaml describes. No account key is ever rendered into the chart.
# --------------------------------------------------------------------------- #
resource "azurerm_storage_account" "files" {
  name                            = local.storage_name
  location                        = azurerm_resource_group.this.location
  resource_group_name             = azurerm_resource_group.this.name
  account_tier                    = "Standard"
  account_replication_type        = "LRS"
  min_tls_version                 = "TLS1_2"
  allow_nested_items_to_be_public = false
  shared_access_key_enabled       = false

  tags = local.tags
}

resource "azurerm_storage_container" "files" {
  name                  = "avaloka"
  storage_account_id    = azurerm_storage_account.files.id
  container_access_type = "private"
}

resource "azurerm_user_assigned_identity" "app" {
  name                = "${local.name}-app"
  location            = azurerm_resource_group.this.location
  resource_group_name = azurerm_resource_group.this.name

  tags = local.tags
}

resource "azurerm_federated_identity_credential" "app" {
  for_each = toset(var.app_service_accounts)

  name                = "${local.name}-${each.value}"
  resource_group_name = azurerm_resource_group.this.name
  parent_id           = azurerm_user_assigned_identity.app.id
  audience            = ["api://AzureADTokenExchange"]
  issuer              = azurerm_kubernetes_cluster.this.oidc_issuer_url
  subject             = "system:serviceaccount:${var.app_namespace}:${each.value}"
}

resource "azurerm_role_assignment" "blob" {
  scope                = azurerm_storage_account.files.id
  role_definition_name = "Storage Blob Data Contributor"
  principal_id         = azurerm_user_assigned_identity.app.principal_id
}

# --------------------------------------------------------------------------- #
# Budget alarm on the run's resource group: a backstop, not a control. Azure
# reports cost with a lag of hours; the --max-hours cap in run.sh is the control.
# --------------------------------------------------------------------------- #
resource "azurerm_consumption_budget_resource_group" "run" {
  name              = "${local.name}-budget"
  resource_group_id = azurerm_resource_group.this.id

  amount     = var.max_usd
  time_grain = "Monthly"

  time_period {
    start_date = var.budget_start
  }

  notification {
    enabled        = true
    threshold      = 80
    operator       = "GreaterThan"
    threshold_type = "Actual"
    contact_emails = [var.alert_email]
  }

  notification {
    enabled        = true
    threshold      = 100
    operator       = "GreaterThan"
    threshold_type = "Forecasted"
    contact_emails = [var.alert_email]
  }
}
