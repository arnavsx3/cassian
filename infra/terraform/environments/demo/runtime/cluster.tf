resource "aws_cloudwatch_log_group" "cluster" {
  name              = "/aws/eks/${var.cluster_name}/cluster"
  retention_in_days = 7
}
resource "aws_eks_cluster" "cassian" {
  name                          = var.cluster_name
  role_arn                      = aws_iam_role.cluster.arn
  version                       = var.kubernetes_version
  bootstrap_self_managed_addons = false
  enabled_cluster_log_types     = ["api", "audit", "authenticator", "controllerManager", "scheduler"]
  access_config {
    authentication_mode                         = "API"
    bootstrap_cluster_creator_admin_permissions = var.bootstrap_creator_admin
  }
  vpc_config {
    subnet_ids              = [for subnet in aws_subnet.workers : subnet.id]
    endpoint_private_access = true
    endpoint_public_access  = true
    public_access_cidrs     = var.public_access_cidrs
  }
  kubernetes_network_config { ip_family = "ipv4" }
  upgrade_policy { support_type = "STANDARD" }
  depends_on = [aws_iam_role_policy_attachment.cluster, aws_cloudwatch_log_group.cluster]
  lifecycle {
    precondition {
      condition     = var.foundation.schema_version == 1 && var.foundation.account_id == var.account_id && var.foundation.region == var.region
      error_message = "Foundation outputs must belong to this account, region, and supported schema."
    }
    precondition {
      condition     = var.bootstrap_creator_admin || length(var.admin_principal_arns) > 0
      error_message = "Provide an explicit administrator when disabling creator access."
    }
  }
}
resource "aws_eks_access_entry" "admin" {
  for_each      = var.admin_principal_arns
  cluster_name  = aws_eks_cluster.cassian.name
  principal_arn = each.value
  type          = "STANDARD"
}
resource "aws_eks_access_policy_association" "admin" {
  for_each      = aws_eks_access_entry.admin
  cluster_name  = aws_eks_cluster.cassian.name
  principal_arn = each.value.principal_arn
  policy_arn    = "arn:aws:eks::aws:cluster-access-policy/AmazonEKSClusterAdminPolicy"
  access_scope { type = "cluster" }
}
resource "aws_eks_addon" "cni" {
  cluster_name                = aws_eks_cluster.cassian.name
  addon_name                  = "vpc-cni"
  addon_version               = "v1.22.4-eksbuild.3"
  resolve_conflicts_on_update = "PRESERVE"
}
locals {
  pools = {
    on-demand = { capacity = "ON_DEMAND", desired = 2, minimum = 1, maximum = 2 }
    spot      = { capacity = "SPOT", desired = 1, minimum = 0, maximum = 2 }
  }
}
resource "aws_eks_node_group" "workers" {
  for_each        = local.pools
  cluster_name    = aws_eks_cluster.cassian.name
  node_group_name = "cassian-${each.key}"
  node_role_arn   = aws_iam_role.node.arn
  subnet_ids      = [for subnet in aws_subnet.workers : subnet.id]
  ami_type        = "AL2023_x86_64_STANDARD"
  instance_types  = var.instance_types
  disk_size       = 20
  capacity_type   = each.value.capacity
  scaling_config {
    desired_size = each.value.desired
    min_size     = each.value.minimum
    max_size     = each.value.maximum
  }
  labels = { "cassian.io/capacity" = each.key }
  dynamic "taint" {
    for_each = each.key == "spot" ? [1] : []
    content {
      key    = "cassian.io/spot"
      value  = "true"
      effect = "NO_SCHEDULE"
    }
  }
  node_repair_config { enabled = false }
  update_config { max_unavailable = 1 }
  depends_on = [aws_iam_role_policy_attachment.node, aws_eks_addon.cni, aws_route_table_association.workers, aws_route.internet]
}
resource "aws_eks_addon" "platform" {
  for_each                    = { coredns = "v1.14.7-eksbuild.10", kube-proxy = "v1.36.0-eksbuild.25" }
  cluster_name                = aws_eks_cluster.cassian.name
  addon_name                  = each.key
  addon_version               = each.value
  resolve_conflicts_on_update = "PRESERVE"
  depends_on                  = [aws_eks_node_group.workers]
}
output "deployment" {
  value = merge(var.foundation, {
    cluster_name          = aws_eks_cluster.cassian.name
    cluster_context       = aws_eks_cluster.cassian.arn
    namespace             = "cassian"
    api_role_arn          = aws_iam_role.workload["api"].arn
    controller_role_arn   = aws_iam_role.workload["controller"].arn
    worker_role_arn       = aws_iam_role.workload["worker"].arn
    alert_topic_arn       = aws_sns_topic.alerts.arn
    alertmanager_role_arn = aws_iam_role.alertmanager.arn
  })
}
