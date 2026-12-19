locals {
  name = "moduta-${var.environment}-redis"
  port = 6379
}

resource "aws_elasticache_subnet_group" "this" {
  name       = local.name
  subnet_ids = var.data_subnet_ids
}

# 만료 전 세션과 한도 카운터를 축출하지 않는다. OOM 쓰기 오류는 호출자가 처리한다.
resource "aws_elasticache_parameter_group" "this" {
  name   = local.name
  family = "redis7"

  parameter {
    name  = "maxmemory-policy"
    value = "noeviction"
  }
}

resource "aws_elasticache_replication_group" "this" {
  replication_group_id = local.name
  description          = "MoDuTa ${var.environment} sessions and request limits"
  engine               = "redis"
  engine_version       = var.engine_version
  node_type            = var.node_type
  parameter_group_name = aws_elasticache_parameter_group.this.name

  # num_cache_clusters와 혼용하지 않고 Primary 한 대와 복제본 0대를 지정한다.
  cluster_mode               = "disabled"
  num_node_groups            = 1
  replicas_per_node_group    = 0
  automatic_failover_enabled = false
  multi_az_enabled           = false

  subnet_group_name          = aws_elasticache_subnet_group.this.name
  security_group_ids         = [aws_security_group.this.id]
  port                       = local.port
  at_rest_encryption_enabled = true
  transit_encryption_enabled = true
  transit_encryption_mode    = "required"
  user_group_ids             = [var.user_group_id]
}
