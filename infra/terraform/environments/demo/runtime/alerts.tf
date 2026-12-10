# Alertmanager publishes Cassian alerts to this SNS topic through IRSA. An email
# subscription is created when alert_email is set; AWS sends a confirmation
# email that must be accepted after each rebuild.

resource "aws_sns_topic" "alerts" {
  name = "cassian-alerts"
}

resource "aws_sns_topic_subscription" "email" {
  count     = var.alert_email == "" ? 0 : 1
  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = var.alert_email
}

resource "aws_iam_role" "alertmanager" {
  name = "CassianAlertmanagerRole"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Federated = aws_iam_openid_connect_provider.cluster.arn }
      Action    = "sts:AssumeRoleWithWebIdentity"
      Condition = { StringEquals = {
        "${local.issuer}:aud" = "sts.amazonaws.com"
        "${local.issuer}:sub" = "system:serviceaccount:monitoring:kube-prometheus-stack-alertmanager"
      } }
    }]
  })
}

resource "aws_iam_role_policy" "alertmanager" {
  name = "CassianAlertPublishPolicy"
  role = aws_iam_role.alertmanager.id
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sns:Publish", Resource = aws_sns_topic.alerts.arn }]
  })
}
