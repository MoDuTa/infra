locals {
  region          = "ap-northeast-2"
  namespace       = "kube-system"
  service_account = "aws-load-balancer-controller"
}

resource "aws_iam_role" "controller" {
  count = var.create_role ? 1 : 0

  name = "${var.cluster_name}-alb-controller"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "pods.eks.amazonaws.com" }
      Action    = ["sts:AssumeRole", "sts:TagSession"]
      Condition = {
        StringEquals = {
          "aws:RequestTag/eks-cluster-arn"            = "arn:aws:eks:${local.region}:${var.aws_account_id}:cluster/${var.cluster_name}"
          "aws:RequestTag/kubernetes-namespace"       = local.namespace
          "aws:RequestTag/kubernetes-service-account" = local.service_account
        }
      }
    }]
  })
}

resource "aws_eks_pod_identity_association" "controller" {
  cluster_name    = var.cluster_name
  namespace       = local.namespace
  service_account = local.service_account
  role_arn        = var.create_role ? aws_iam_role.controller[0].arn : var.existing_role_arn

  depends_on = [aws_iam_role_policy.controller]
}
