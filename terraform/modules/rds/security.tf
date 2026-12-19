resource "aws_security_group" "this" {
  name        = local.name
  description = "Private PostgreSQL access from approved application security groups"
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
  from_port                    = local.port
  to_port                      = local.port
}
