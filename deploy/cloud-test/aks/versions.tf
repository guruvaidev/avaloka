terraform {
  required_version = ">= 1.5"

  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = "~> 4.0"
    }
  }
}

provider "azurerm" {
  subscription_id = var.subscription_id

  features {
    resource_group {
      # Keep the default (true): destroy FAILS if the group holds anything
      # Terraform did not create, instead of deleting it. Nothing but this run's
      # resources should ever be in the group; if something is, a human looks.
      prevent_deletion_if_contains_resources = true
    }
  }
}
