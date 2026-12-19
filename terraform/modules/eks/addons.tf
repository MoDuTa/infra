locals {
  cni_version = try([for n in regex("^v([0-9]+)[.]([0-9]+)[.]([0-9]+)-", var.addon_versions["vpc-cni"]) : tonumber(n)], null)
}

# 노드가 합류하기 전에 네트워크용 DaemonSet과 aws-node의 IAM 연결을 준비한다.
resource "aws_eks_addon" "agent" {
  cluster_name  = aws_eks_cluster.this.name
  addon_name    = "eks-pod-identity-agent"
  addon_version = lookup(var.addon_versions, "eks-pod-identity-agent", null)
}

resource "aws_eks_addon" "cni" {
  cluster_name  = aws_eks_cluster.this.name
  addon_name    = "vpc-cni"
  addon_version = lookup(var.addon_versions, "vpc-cni", null)

  pod_identity_association {
    service_account = "aws-node"
    role_arn        = var.role_arns.cni
  }

  depends_on = [aws_eks_addon.agent]
}

# null은 신규 설치 시 EKS 기본 빌드를 사용한다. 기존 설치의 마이너 업그레이드는 직접 지정한다.
resource "aws_eks_addon" "proxy" {
  cluster_name  = aws_eks_cluster.this.name
  addon_name    = "kube-proxy"
  addon_version = lookup(var.addon_versions, "kube-proxy", null)
}

# Deployment인 CoreDNS는 실행할 워커가 있어야 정상 상태가 된다.
resource "aws_eks_addon" "dns" {
  cluster_name  = aws_eks_cluster.this.name
  addon_name    = "coredns"
  addon_version = lookup(var.addon_versions, "coredns", null)

  depends_on = [aws_eks_node_group.this]
}
