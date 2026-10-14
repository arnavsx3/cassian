mock_provider "aws" {}
variables { account_id = "123456789012" }
run "durable_foundation" {
  command = plan
  assert {
    condition     = aws_dynamodb_table.jobs.hash_key == "job_id" && aws_dynamodb_table.jobs.billing_mode == "PAY_PER_REQUEST" && aws_dynamodb_table.jobs.deletion_protection_enabled
    error_message = "The authoritative job table must preserve its key, billing and deletion protection."
  }
  assert {
    condition     = aws_dynamodb_table.jobs.point_in_time_recovery[0].recovery_period_in_days == 35
    error_message = "Keep the documented 35-day PITR window."
  }
  assert {
    condition     = aws_s3_bucket_versioning.checkpoints.versioning_configuration[0].status == "Enabled" && !aws_s3_bucket.checkpoints.force_destroy
    error_message = "Checkpoint storage must be versioned and cannot be force emptied."
  }
  assert {
    condition     = alltrue([for repository in aws_ecr_repository.images : repository.image_tag_mutability == "IMMUTABLE" && !repository.force_delete])
    error_message = "Source image tags must be immutable and survive ordinary teardown."
  }
}
