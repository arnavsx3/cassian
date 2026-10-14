mock_provider "aws" {}
variables { account_id = "123456789012" }
run "state_storage" {
  command = plan
  assert {
    condition     = aws_s3_bucket_versioning.state.versioning_configuration[0].status == "Enabled" && !aws_s3_bucket.state.force_destroy && aws_s3_bucket_public_access_block.state.block_public_policy
    error_message = "Terraform state must be private, versioned and retained."
  }
}
