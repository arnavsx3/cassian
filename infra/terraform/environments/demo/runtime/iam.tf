resource "aws_iam_role" "cluster" {
  name = "CassianEKSClusterRole"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "eks.amazonaws.com" }, Action = ["sts:AssumeRole", "sts:TagSession"] }]
  })
}
resource "aws_iam_role_policy_attachment" "cluster" {
  role       = aws_iam_role.cluster.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonEKSClusterPolicy"
}
resource "aws_iam_role" "node" {
  name = "CassianEKSNodeRole"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "ec2.amazonaws.com" }, Action = "sts:AssumeRole" }]
  })
}
resource "aws_iam_role_policy_attachment" "node" {
  for_each   = toset(["AmazonEKSWorkerNodePolicy", "AmazonEC2ContainerRegistryPullOnly", "AmazonEKS_CNI_Policy"])
  role       = aws_iam_role.node.name
  policy_arn = "arn:aws:iam::aws:policy/${each.value}"
}
resource "aws_iam_openid_connect_provider" "cluster" {
  url            = aws_eks_cluster.cassian.identity[0].oidc[0].issuer
  client_id_list = ["sts.amazonaws.com"]
}
locals {
  issuer = trimprefix(aws_iam_openid_connect_provider.cluster.url, "https://")
  workload_roles = {
    api        = { name = "CassianApiRole", policy = "CassianApiDataPolicy", service_account = "cassian-api" }
    controller = { name = "CassianControllerRole", policy = "CassianControllerDataPolicy", service_account = "cassian-controller" }
    worker     = { name = "CassianWorkerRole", policy = "CassianWorkerDataPolicy", service_account = "cassian-worker" }
  }
  table_arn      = "arn:aws:dynamodb:${var.region}:${var.account_id}:table/${var.foundation.dynamodb_table}"
  checkpoint_arn = "arn:aws:s3:::${var.foundation.checkpoint_bucket}/${var.foundation.checkpoint_prefix}/*"
  bucket_arn     = "arn:aws:s3:::${var.foundation.checkpoint_bucket}"
  # Trip aggregation reads its dataset and writes results in the same bucket.
  input_arn  = "${local.bucket_arn}/cassian/input/*"
  output_arn = "${local.bucket_arn}/cassian/output/*"
  data_statements = {
    api = [{
      Effect    = "Allow"
      Action    = ["s3:ListBucket"]
      Resource  = local.bucket_arn
      Condition = { StringLike = { "s3:prefix" = ["cassian/input/*"] } }
    }]
    controller = []
    worker = [
      { Effect = "Allow", Action = ["s3:GetObject"], Resource = local.input_arn },
      { Effect = "Allow", Action = ["s3:GetObject", "s3:PutObject"], Resource = local.output_arn },
    ]
  }
}
resource "aws_iam_role" "workload" {
  for_each = local.workload_roles
  name     = each.value.name
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Federated = aws_iam_openid_connect_provider.cluster.arn }
      Action    = "sts:AssumeRoleWithWebIdentity"
      Condition = { StringEquals = {
        "${local.issuer}:aud" = "sts.amazonaws.com"
        "${local.issuer}:sub" = "system:serviceaccount:cassian:${each.value.service_account}"
      } }
    }]
  })
}
resource "aws_iam_role_policy" "workload" {
  for_each = local.workload_roles
  name     = each.value.policy
  role     = aws_iam_role.workload[each.key].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat([{
      Effect   = "Allow"
      Action   = each.key == "worker" ? ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:DescribeTable"] : ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:Scan", "dynamodb:DescribeTable"]
      Resource = local.table_arn
      }], each.key == "api" ? [] : [{
      Effect   = "Allow"
      Action   = each.key == "worker" ? ["s3:GetObject", "s3:PutObject"] : ["s3:GetObject"]
      Resource = local.checkpoint_arn
    }], local.data_statements[each.key])
  })
}
