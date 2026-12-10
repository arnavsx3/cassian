# AWS FIS sends a real Spot interruption to the instance a drill tags with
# cassian-drill=target: a rebalance recommendation, the two-minute
# interruption notice, then termination. Tagging lets the drill choose the
# node that runs its worker. The template is free; only experiments are billed.

resource "aws_iam_role" "fis" {
  name = "CassianFisDrillRole"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "fis.amazonaws.com" }
      Action    = "sts:AssumeRole"
      Condition = { StringEquals = { "aws:SourceAccount" = var.account_id } }
    }]
  })
}

resource "aws_iam_role_policy" "fis" {
  name = "CassianFisSpotInterruptionPolicy"
  role = aws_iam_role.fis.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect    = "Allow"
        Action    = "ec2:SendSpotInstanceInterruptions"
        Resource  = "arn:aws:ec2:${var.region}:${var.account_id}:instance/*"
        Condition = { StringEquals = { "aws:ResourceTag/${local.drill_tag_key}" = local.drill_tag_value } }
      },
      {
        Effect   = "Allow"
        Action   = "ec2:DescribeInstances"
        Resource = "*"
      },
    ]
  })
}

locals {
  drill_tag_key   = "cassian-drill"
  drill_tag_value = "target"
}

resource "aws_fis_experiment_template" "spot_interruption" {
  description = "Interrupt the Spot instance tagged ${local.drill_tag_key}=${local.drill_tag_value}"
  role_arn    = aws_iam_role.fis.arn

  stop_condition {
    source = "none"
  }

  action {
    name      = "interrupt-spot-instance"
    action_id = "aws:ec2:send-spot-instance-interruptions"

    parameter {
      key   = "durationBeforeInterruption"
      value = "PT2M"
    }

    target {
      key   = "SpotInstances"
      value = "drill-target"
    }
  }

  target {
    name           = "drill-target"
    resource_type  = "aws:ec2:spot-instance"
    selection_mode = "ALL"

    resource_tag {
      key   = local.drill_tag_key
      value = local.drill_tag_value
    }

    filter {
      path   = "State.Name"
      values = ["running"]
    }
  }

  experiment_options {
    empty_target_resolution_mode = "fail"
  }

  tags = { Name = "cassian-spot-interruption" }
}
