variable "run_id" {
  description = "Unique run identifier. Becomes the value of the avaloka-test tag and the prefix of every name."
  type        = string

  validation {
    condition     = can(regex("^avt-[a-z0-9-]{4,24}$", var.run_id))
    error_message = "run_id must look like avt-<lowercase letters, digits, dashes>, 8 to 28 characters."
  }
}

variable "region" {
  description = "AWS region. us-east-2 (Ohio) is list-priced the same as us-east-1 and has deep Spot capacity; override to test elsewhere."
  type        = string
  default     = "us-east-2"
}

variable "expires_at" {
  description = "UTC expiry stamp (YYYY-MM-DDThh-mm-ssZ, tag-safe) written to the avaloka-expires tag."
  type        = string
}

variable "caller_cidr" {
  description = "The caller's public address as a /32. The only CIDR allowed to reach the Kubernetes API endpoint."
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

variable "alert_email" {
  description = "Address that receives the budget alarm."
  type        = string

  validation {
    condition     = can(regex("^[^@\\s]+@[^@\\s]+$", var.alert_email))
    error_message = "alert_email must be an email address."
  }
}

variable "kubernetes_version" {
  description = "EKS control plane version. Empty lets EKS choose its current default."
  type        = string
  default     = null
}

variable "node_count" {
  description = "Worker nodes. The stack needs room for a Ray head plus workers, so 2 is the floor."
  type        = number
  default     = 2
}

variable "node_instance_types" {
  description = "Spot pools need several types so a capacity shortage in one does not stall the run. Default: 2 vCPU / 8 GiB. The chart requests about 1.5 vCPU and 5 GiB in total with a Ray head and one worker; use the xlarge set (4 vCPU / 16 GiB) if the large nodes run out of memory."
  type        = list(string)
  default     = ["t3.large", "t3a.large", "m5.large", "m5a.large"]
}

variable "capacity_type" {
  description = "SPOT (cheapest, can be reclaimed mid-run) or ON_DEMAND."
  type        = string
  default     = "SPOT"

  validation {
    condition     = contains(["SPOT", "ON_DEMAND"], var.capacity_type)
    error_message = "capacity_type must be SPOT or ON_DEMAND."
  }
}

variable "node_disk_gib" {
  type    = number
  default = 30
}

variable "app_namespace" {
  description = "Namespace the chart is installed into. The IRSA trust policy is scoped to it."
  type        = string
  default     = "avaloka"
}

variable "app_service_accounts" {
  description = "ServiceAccounts allowed to assume the application role."
  type        = list(string)
  default     = ["avaloka", "avaloka-celery"]
}
