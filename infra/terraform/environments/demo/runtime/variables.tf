variable "foundation" {
  type = object({
    schema_version    = number
    account_id        = string
    region            = string
    dynamodb_table    = string
    checkpoint_bucket = string
    checkpoint_prefix = string
    api_repository    = string
    worker_repository = string
  })
}
variable "cluster_name" {
  type    = string
  default = "cassian-demo"
}
variable "kubernetes_version" {
  type    = string
  default = "1.36"
}
variable "availability_zones" {
  type    = list(string)
  default = ["us-east-1a", "us-east-1b"]
  validation {
    condition     = length(distinct(var.availability_zones)) == 2
    error_message = "Choose two distinct, EKS-supported availability zones in the target region."
  }
}
variable "public_access_cidrs" {
  type = list(string)
  validation {
    condition     = length(var.public_access_cidrs) > 0 && alltrue([for cidr in var.public_access_cidrs : can(cidrnetmask(cidr)) && try(tonumber(split("/", cidr)[1]), 0) > 0])
    error_message = "Provide explicit IPv4 operator CIDRs; unrestricted public EKS access is not allowed."
  }
}
variable "admin_principal_arns" {
  type    = set(string)
  default = []
  validation {
    condition     = alltrue([for arn in var.admin_principal_arns : can(regex("^arn:aws:iam::[0-9]{12}:(role|user)/", arn))])
    error_message = "EKS access entries require IAM role or user ARNs, not root or STS session ARNs."
  }
}
variable "bootstrap_creator_admin" {
  type        = bool
  default     = true
  description = "Preserve aws-login root creator access; supply explicit IAM access entries for role-based operators."
}
variable "alert_email" {
  type        = string
  default     = ""
  description = "Email address subscribed to the cassian-alerts SNS topic; empty for none."
}
variable "instance_types" {
  type    = list(string)
  default = ["m7i-flex.large"]
}
