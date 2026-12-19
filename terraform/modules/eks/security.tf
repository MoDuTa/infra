# EKS 관리 SG의 자체 통신은 유지하고 추가 SG는 제어 영역 ENI에만 연결한다.
resource "aws_security_group" "api" {
  name        = "${local.cluster_name}-private-api"
  description = "Private EKS API access for the approved operator security group"
  vpc_id      = var.vpc_id
}

resource "aws_vpc_security_group_ingress_rule" "operator" {
  security_group_id            = aws_security_group.api.id
  referenced_security_group_id = var.operator_security_group_id
  ip_protocol                  = "tcp"
  from_port                    = 443
  to_port                      = 443
}

resource "aws_eks_access_entry" "operator" {
  cluster_name  = aws_eks_cluster.this.name
  principal_arn = var.admin_role_arn
  type          = "STANDARD"

  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_eks_access_policy_association" "operator" {
  cluster_name  = aws_eks_access_entry.operator.cluster_name
  principal_arn = aws_eks_access_entry.operator.principal_arn
  policy_arn    = "arn:aws:eks::aws:cluster-access-policy/AmazonEKSClusterAdminPolicy"

  access_scope {
    type = "cluster"
  }

  lifecycle {
    create_before_destroy = true
  }
}
