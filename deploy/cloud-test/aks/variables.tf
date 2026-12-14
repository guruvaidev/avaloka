variable "run_id" {
  description = "Unique run identifier. Becomes the value of the avaloka-test tag and the prefix of every name."
  type        = string

  validation {
    condition     = can(regex("^avt-[a-z0-9-]{4,24}$", var.run_id))
    error_message = "run_id must look like avt-<lowercase letters, digits, dashes>, 8 to 28 characters."
  }
}

variable "subscription_id" {
  description = "Azure subscription id. No default: you choose it."
  type        = string
}

variable "location" {
  description = "Azure region. No default: you choose it."
  type        = string
}

variable "expires_at" {
  description = "UTC expiry stamp (YYYY-MM-DDThh-mm-ssZ, tag-safe) written to the avaloka-expires tag."
  type        = string
}

variable "caller_cidr" {
  description = "The caller's public address as a /32. The only CIDR allowed to reach the Kubernetes API server."
  type        = string

  validation {
    condition     = can(cidrnetmask(var.caller_cidr)) && !contains(["0.0.0.0/0", "::/0"], var.caller_cidr) && endswith(var.caller_cidr, "/32")
    error_message = "caller_cidr must be a single address (/32), never 0.0.0.0/0."
  }
}

variable "max_usd" {
  description = "Spend cap in USD. Drives the budget alarm."
  type        = number
}

variable "budget_start" {
  description = "First day of the current month, YYYY-MM-01T00:00:00Z. Passed in so the plan has no timestamp() churn."
  type        = string
}

variable "alert_email" {
  description = "Address that receives the budget alarm."
  type        = string

  validation {
    condition     = can(regex("^[^@\\s]+@[^@\\s]+$", var.alert_email))
    error_message = "alert_email must be an email address."
  }
}

variable "kubernetes_version" {
  description = "AKS version. Empty lets AKS choose its current default."
  type        = string
  default     = null
}

variable "node_vm_size" {
  description = "4 vCPU / 16 GiB."
  type        = string
  default     = "Standard_D4s_v5"
}

variable "user_pool_spot" {
  description = "Run the second node as a Spot VM. Off by default: AKS taints Spot nodes, so Avaloka's pods (which carry no toleration) would not schedule on it and the run would effectively have one node."
  type        = bool
  default     = false
}

variable "node_disk_gib" {
  type    = number
  default = 64
}

variable "app_namespace" {
  type    = string
  default = "avaloka"
}

variable "app_service_accounts" {
  description = "ServiceAccounts allowed to use the workload identity."
  type        = list(string)
  default     = ["avaloka", "avaloka-celery"]
}
