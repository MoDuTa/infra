locals {
  target_ports = { gateway = 8080, admin_web = 3000 }
}

# 이 SG의 전체 규칙을 한곳에서 관리한다. 승인 전에는 VPC 내부에서도 수신하지 않는다.
resource "aws_security_group" "frontend" {
  name        = "${var.cluster_name}-internal-alb"
  description = "Internal ALB to central workers only"
  vpc_id      = var.vpc_id
  ingress     = []

  dynamic "egress" {
    for_each = local.target_ports
    content {
      protocol        = "tcp"
      from_port       = egress.value
      to_port         = egress.value
      security_groups = [var.target_security_group_id]
    }
  }
}

# 대상 SG는 EKS 모듈이 생성한다. 규칙 키가 계획 시점에 미확정인 SG ID에 의존하지 않는다.
resource "aws_vpc_security_group_ingress_rule" "target" {
  for_each = local.target_ports

  security_group_id            = var.target_security_group_id
  referenced_security_group_id = aws_security_group.frontend.id
  ip_protocol                  = "tcp"
  from_port                    = each.value
  to_port                      = each.value
}
