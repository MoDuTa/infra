locals {
  cluster_name = "moduta-${var.environment}"
  trust = {
    cluster = {
      Principal = { Service = "eks.amazonaws.com" }
      Action    = ["sts:AssumeRole"]
    }
    node = {
      Principal = { Service = "ec2.amazonaws.com" }
      Action    = ["sts:AssumeRole"]
    }
    cni = {
      Principal = { Service = "pods.eks.amazonaws.com" }
      Action    = ["sts:AssumeRole", "sts:TagSession"]
      Condition = {
        StringEquals = {
          "aws:RequestTag/eks-cluster-arn"            = "arn:aws:eks:${var.aws_region}:${var.aws_account_id}:cluster/${local.cluster_name}"
          "aws:RequestTag/kubernetes-namespace"       = "kube-system"
          "aws:RequestTag/kubernetes-service-account" = "aws-node"
        }
      }
    }
  }

  # IPv4 CNI 권한은 aws-node만 사용하고 워커에는 ECR 다운로드 권한만 추가한다.
  policy_roles = {
    AmazonEKSClusterPolicy             = "cluster"
    AmazonEKSWorkerNodePolicy          = "node"
    AmazonEC2ContainerRegistryPullOnly = "node"
    AmazonEKS_CNI_Policy               = "cni"
  }
}

resource "aws_iam_role" "this" {
  for_each = { for key, trust in local.trust : key => trust if var.create_roles }

  name = "${local.cluster_name}-eks-${each.key}"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [merge({ Effect = "Allow" }, each.value)]
  })
}

resource "aws_iam_role_policy_attachment" "this" {
  for_each = var.create_roles ? local.policy_roles : {}

  role       = aws_iam_role.this[each.value].name
  policy_arn = "arn:aws:iam::aws:policy/${each.key}"
}
