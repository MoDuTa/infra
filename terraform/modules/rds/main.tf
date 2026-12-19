locals {
  name = "moduta-${var.environment}-postgres"
  port = 5432
}

resource "aws_db_subnet_group" "this" {
  name       = local.name
  subnet_ids = var.data_subnet_ids
}

resource "aws_db_parameter_group" "this" {
  name   = "${local.name}-${var.engine_version}"
  family = "postgres${var.engine_version}"

  parameter {
    name         = "rds.force_ssl"
    value        = "1"
    apply_method = "pending-reboot"
  }

  lifecycle {
    create_before_destroy = true
  }
}

# 내장 리소스의 ID는 상태에 유지되며 모듈을 폐기하고 다시 만들면 새로 발급된다.
resource "terraform_data" "snapshot_generation" {}

resource "aws_db_instance" "this" {
  identifier                  = local.name
  engine                      = "postgres"
  engine_version              = var.engine_version
  engine_lifecycle_support    = "open-source-rds-extended-support-disabled"
  instance_class              = var.instance_class
  db_name                     = "moduta"
  username                    = "modutaadmin"
  manage_master_user_password = true

  db_subnet_group_name   = aws_db_subnet_group.this.name
  parameter_group_name   = aws_db_parameter_group.this.name
  vpc_security_group_ids = [aws_security_group.this.id]
  port                   = local.port
  publicly_accessible    = false
  multi_az               = false

  storage_type          = "gp3"
  storage_encrypted     = true
  allocated_storage     = var.allocated_storage
  max_allocated_storage = 0

  backup_retention_period      = var.backup_retention_period
  maintenance_window           = var.maintenance_window
  auto_minor_version_upgrade   = true
  allow_major_version_upgrade  = false
  monitoring_interval          = 0
  performance_insights_enabled = false

  deletion_protection       = var.deletion_protection
  skip_final_snapshot       = false
  final_snapshot_identifier = "${local.name}-final-${terraform_data.snapshot_generation.id}"
  copy_tags_to_snapshot     = true

  # 모듈 폐기 시 보호된 DB보다 먼저 클라이언트 규칙이 삭제되지 않게 한다.
  depends_on = [aws_vpc_security_group_ingress_rule.client]
}
