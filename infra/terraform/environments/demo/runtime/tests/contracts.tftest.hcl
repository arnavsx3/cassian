mock_provider "aws" {}
variables {
  account_id          = "123456789012"
  public_access_cidrs = ["192.0.2.1/32"]
  foundation = {
    schema_version    = 1
    account_id        = "123456789012"
    region            = "us-east-1"
    dynamodb_table    = "cassian-jobs"
    checkpoint_bucket = "cassian-checkpoints-123456789012-us-east-1"
    checkpoint_prefix = "cassian/checkpoints"
    api_repository    = "123456789012.dkr.ecr.us-east-1.amazonaws.com/cassian-api"
    worker_repository = "123456789012.dkr.ecr.us-east-1.amazonaws.com/cassian-worker"
  }
}
run "placement_contract" {
  command = plan
  assert {
    condition     = aws_eks_node_group.workers["spot"].labels["cassian.io/capacity"] == "spot" && one(aws_eks_node_group.workers["spot"].taint).effect == "NO_SCHEDULE" && one(aws_eks_node_group.workers["spot"].taint).key == "cassian.io/spot"
    error_message = "Spot nodes must match the worker launcher selectors and toleration."
  }
  assert {
    condition     = aws_eks_node_group.workers["on-demand"].labels["cassian.io/capacity"] == "on-demand" && length(aws_eks_node_group.workers["on-demand"].taint) == 0 && aws_eks_node_group.workers["on-demand"].scaling_config[0].desired_size == 2
    error_message = "Keep On-Demand fallback capacity available without the Spot taint."
  }
  assert {
    condition     = aws_eks_cluster.cassian.vpc_config[0].endpoint_private_access && aws_eks_cluster.cassian.vpc_config[0].public_access_cidrs == toset(["192.0.2.1/32"])
    error_message = "EKS must have private connectivity and restricted operator access."
  }
  assert {
    condition     = jsondecode(aws_iam_role_policy.workload["worker"].policy).Statement[1].Resource == "arn:aws:s3:::cassian-checkpoints-123456789012-us-east-1/cassian/checkpoints/*" && !contains(jsondecode(aws_iam_role_policy.workload["worker"].policy).Statement[1].Action, "s3:DeleteObject")
    error_message = "Workers can publish checkpoints only inside the application prefix and cannot delete them."
  }
  assert {
    condition     = length(jsondecode(aws_iam_role_policy.workload["api"].policy).Statement) == 2 && jsondecode(aws_iam_role_policy.workload["api"].policy).Statement[1].Action == ["s3:ListBucket"] && jsondecode(aws_iam_role_policy.workload["controller"].policy).Statement[1].Action == ["s3:GetObject"]
    error_message = "Keep the API to the table and input listing, and the controller to checkpoint reads."
  }
}
run "reject_wrong_foundation" {
  command = plan
  variables { account_id = "999999999999" }
  expect_failures = [aws_eks_cluster.cassian]
}
run "reject_unrestricted_endpoint" {
  command = plan
  variables { public_access_cidrs = ["0.0.0.0/0"] }
  expect_failures = [var.public_access_cidrs]
}

override_resource {
  target          = aws_eks_cluster.cassian
  override_during = plan
  values = {
    identity = [{ oidc = [{ issuer = "https://oidc.eks.us-east-1.amazonaws.com/id/TEST" }] }]
  }
}
override_resource {
  target          = aws_iam_openid_connect_provider.cluster
  override_during = plan
  values = {
    arn = "arn:aws:iam::123456789012:oidc-provider/oidc.eks.us-east-1.amazonaws.com/id/TEST"
    url = "https://oidc.eks.us-east-1.amazonaws.com/id/TEST"
  }
}
run "irsa_identity_boundary" {
  command = plan
  assert {
    condition = alltrue([for key, role in aws_iam_role.workload :
      jsondecode(role.assume_role_policy).Statement[0].Condition.StringEquals["oidc.eks.us-east-1.amazonaws.com/id/TEST:sub"] == "system:serviceaccount:cassian:cassian-${key}" &&
      jsondecode(role.assume_role_policy).Statement[0].Condition.StringEquals["oidc.eks.us-east-1.amazonaws.com/id/TEST:aud"] == "sts.amazonaws.com"
    ])
    error_message = "Each workload trust must bind its exact namespace, service account, and STS audience."
  }
}
run "reject_alternate_unrestricted_endpoint" {
  command = plan
  variables { public_access_cidrs = ["192.0.2.1/0"] }
  expect_failures = [var.public_access_cidrs]
}

run "fis_drill_scope" {
  command = plan

  assert {
    condition     = one(aws_fis_experiment_template.spot_interruption.action).action_id == "aws:ec2:send-spot-instance-interruptions" && one(one(aws_fis_experiment_template.spot_interruption.target).resource_tag).key == "cassian-drill"
    error_message = "The drill must send a Spot interruption only to the instance it tags."
  }

  assert {
    condition     = jsondecode(aws_iam_role_policy.fis.policy).Statement[0].Condition.StringEquals["aws:ResourceTag/cassian-drill"] == "target"
    error_message = "FIS may interrupt only instances tagged as the drill target."
  }
}

run "trip_data_scope" {
  command = plan

  assert {
    condition     = jsondecode(aws_iam_role_policy.workload["worker"].policy).Statement[2].Resource == "arn:aws:s3:::cassian-checkpoints-123456789012-us-east-1/cassian/input/*" && jsondecode(aws_iam_role_policy.workload["worker"].policy).Statement[2].Action == ["s3:GetObject"]
    error_message = "Workers may only read the trip dataset."
  }

  assert {
    condition     = jsondecode(aws_iam_role_policy.workload["api"].policy).Statement[1].Condition.StringLike["s3:prefix"] == ["cassian/input/*"]
    error_message = "The API may list only the input prefix."
  }
}
