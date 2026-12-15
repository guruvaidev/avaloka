terraform {
  required_version = ">= 1.5"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 5.81, < 7.0"
    }
  }
}

# Every resource carries local.tags explicitly; default_tags is the backstop for
# resources a provider upgrade may add or that a nested block creates.
provider "aws" {
  region = var.region

  default_tags {
    tags = local.tags
  }
}
