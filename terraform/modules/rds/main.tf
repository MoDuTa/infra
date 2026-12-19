locals {
  name = "moduta-${var.environment}-postgres"
  port = 5432

  # 일일 백업 배정 후보(UTC)를 유지보수 시간이 둘로 나눠도 한쪽에 연속 30분이 필요하다.
  backup_start = (var.environment == "sandbox" ? 12 : 13) * 60
  backup_end   = local.backup_start + 8 * 60
  maintenance = var.maintenance_window == null ? null : [
    for part in split("-", var.maintenance_window) : tonumber(substr(part, 4, 2)) * 60 + tonumber(substr(part, 7, 2))
  ]
  # 자정을 넘는다면 종료 시각부터 다음 시작 시각까지의 빈 구간과 후보 구간의 교집합을 구한다.
  backup_minutes = local.maintenance == null ? null : (
    local.maintenance[0] < local.maintenance[1] ?
    min(8 * 60, max(local.maintenance[0] - local.backup_start, local.backup_end - local.maintenance[1])) :
    max(0, min(local.maintenance[0], local.backup_end) - max(local.maintenance[1], local.backup_start))
  )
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

# DB 단독 교체·복원 시 회차를 올려 다음 삭제에 쓸 이름을 별도 변경으로 먼저 저장한다.
resource "terraform_data" "snapshot_generation" {
  triggers_replace = var.snapshot_generation
}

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

  lifecycle {
    precondition {
      condition     = local.backup_minutes == null ? true : local.backup_minutes >= 30
      error_message = "유지보수 시간은 환경 리전의 기본 백업 배정 구간에서 연속 30분 이상을 비워야 합니다."
    }
  }

  # 모듈 폐기 시 보호된 DB보다 먼저 클라이언트 규칙이 삭제되지 않게 한다.
  depends_on = [aws_vpc_security_group_ingress_rule.client]
}
