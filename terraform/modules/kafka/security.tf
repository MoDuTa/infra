resource "aws_security_group" "this" {
  name        = local.name
  description = "Private Kafka client access from approved application security groups"
  vpc_id      = var.vpc_id
  egress      = []
  tags        = { Name = local.name }
}

# SG ID가 아직 정해지지 않아도 서비스 이름으로 규칙 주소를 고정한다.
resource "aws_vpc_security_group_ingress_rule" "client" {
  for_each = var.client_security_group_ids

  security_group_id            = aws_security_group.this.id
  referenced_security_group_id = each.value
  ip_protocol                  = "tcp"
  from_port                    = var.client_port
  to_port                      = var.client_port

  lifecycle {
    precondition {
      condition     = each.value != var.eks_cluster_security_group_id
      error_message = "EKS 공용 보안 그룹을 Kafka에 허용할 수 없습니다. 승인된 전용 SG를 지정하세요."
    }
  }
}
