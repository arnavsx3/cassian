terraform {
  required_version = "~> 1.16.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.68.0"
    }
  }
}
provider "aws" {
  region              = var.region
  allowed_account_ids = [var.account_id]
  default_tags {
    tags = { project = "cassian", environment = "demo", managed_by = "terraform" }
  }
}
variable "account_id" {
  type = string
  validation {
    condition     = can(regex("^[0-9]{12}$", var.account_id))
    error_message = "Provide the intended twelve-digit AWS account ID."
  }
}
variable "region" {
  type    = string
  default = "us-east-1"
}
data "aws_caller_identity" "current" {}
