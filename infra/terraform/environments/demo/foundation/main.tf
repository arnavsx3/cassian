variable "data_deletion_protection" {
  type    = bool
  default = true
}
resource "aws_dynamodb_table" "jobs" {
  name                        = "cassian-jobs"
  billing_mode                = "PAY_PER_REQUEST"
  hash_key                    = "job_id"
  deletion_protection_enabled = var.data_deletion_protection
  attribute {
    name = "job_id"
    type = "S"
  }
  point_in_time_recovery {
    enabled                 = true
    recovery_period_in_days = 35
  }
  server_side_encryption { enabled = true }
}
resource "aws_s3_bucket" "checkpoints" {
  bucket        = "cassian-checkpoints-${var.account_id}-${var.region}"
  force_destroy = false
}
resource "aws_s3_bucket_versioning" "checkpoints" {
  bucket = aws_s3_bucket.checkpoints.id
  versioning_configuration { status = "Enabled" }
}
resource "aws_s3_bucket_public_access_block" "checkpoints" {
  bucket                  = aws_s3_bucket.checkpoints.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}
resource "aws_s3_bucket_server_side_encryption_configuration" "checkpoints" {
  bucket = aws_s3_bucket.checkpoints.id
  rule {
    apply_server_side_encryption_by_default { sse_algorithm = "AES256" }
  }
}
resource "aws_s3_bucket_policy" "checkpoints" {
  bucket = aws_s3_bucket.checkpoints.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "RequireTLS", Effect = "Deny", Principal = "*", Action = "s3:*"
      Resource  = [aws_s3_bucket.checkpoints.arn, "${aws_s3_bucket.checkpoints.arn}/*"]
      Condition = { Bool = { "aws:SecureTransport" = "false" } }
    }]
  })
}
resource "aws_ecr_repository" "images" {
  for_each             = toset(["cassian-api", "cassian-worker"])
  name                 = each.value
  image_tag_mutability = "IMMUTABLE"
  force_delete         = false
  encryption_configuration { encryption_type = "AES256" }
}
output "deployment" {
  value = {
    schema_version    = 1
    account_id        = var.account_id
    region            = var.region
    dynamodb_table    = aws_dynamodb_table.jobs.name
    checkpoint_bucket = aws_s3_bucket.checkpoints.id
    checkpoint_prefix = "cassian/checkpoints"
    api_repository    = aws_ecr_repository.images["cassian-api"].repository_url
    worker_repository = aws_ecr_repository.images["cassian-worker"].repository_url
  }
}
