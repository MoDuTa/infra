mock_provider "aws" {}

variables {
  environment       = "demo"
  vpc_id            = "vpc-00000001"
  data_subnet_ids   = ["subnet-00000001", "subnet-00000002"]
  engine_version    = "16"
  instance_class    = "db.t4g.medium"
  allocated_storage = 50
}

run "demo_single_private_postgres" {
  command = plan

  assert {
    condition = (
      output.identifier == "moduta-demo-postgres" && output.db_name == "moduta" &&
      aws_db_instance.this.engine == "postgres" && aws_db_instance.this.engine_version == "16" &&
      aws_db_instance.this.engine_lifecycle_support == "open-source-rds-extended-support-disabled" &&
      aws_db_instance.this.instance_class == "db.t4g.medium" &&
      !aws_db_instance.this.multi_az && !aws_db_instance.this.publicly_accessible &&
      aws_db_instance.this.storage_type == "gp3" && aws_db_instance.this.allocated_storage == 50 &&
      aws_db_instance.this.storage_encrypted && aws_db_instance.this.max_allocated_storage == 0 &&
      aws_db_instance.this.monitoring_interval == 0 && !aws_db_instance.this.performance_insights_enabled
    )
    error_message = "demo는 기존 Terraform 기준인 암호화된 gp3 50GiB의 사설 Single-AZ DB를 유지하세요."
  }

  assert {
    condition = (
      aws_db_instance.this.manage_master_user_password &&
      aws_db_instance.this.password == null && aws_db_instance.this.password_wo == null &&
      aws_db_instance.this.backup_retention_period == 7 &&
      aws_db_instance.this.deletion_protection && !aws_db_instance.this.skip_final_snapshot &&
      !aws_db_instance.this.allow_major_version_upgrade && aws_db_instance.this.auto_minor_version_upgrade
    )
    error_message = "관리형 암호, 자동 백업, 삭제 보호와 최종 스냅샷을 유지하세요."
  }

  assert {
    condition = (
      aws_db_parameter_group.this.family == "postgres16" &&
      aws_db_instance.this.parameter_group_name == aws_db_parameter_group.this.name &&
      one(aws_db_parameter_group.this.parameter).name == "rds.force_ssl" &&
      one(aws_db_parameter_group.this.parameter).value == "1"
    )
    error_message = "엔진에 맞는 파라미터 그룹으로 TLS를 강제하세요."
  }

  assert {
    condition = (
      output.db_subnet_group_name == "moduta-demo-postgres" &&
      output.db_subnet_group_name == aws_db_subnet_group.this.name &&
      aws_db_subnet_group.this.subnet_ids == toset(var.data_subnet_ids) &&
      aws_security_group.this.vpc_id == var.vpc_id &&
      length(aws_vpc_security_group_ingress_rule.client) == 0 && length(aws_security_group.this.egress) == 0
    )
    error_message = "두 데이터 서브넷만 사용하고 승인 전에는 전용 SG에 허용 규칙을 만들지 마세요."
  }
}

# 모의 공급자가 계산하는 ARN, 주소와 전용 SG 연결을 메모리 안에서 확인한다.
run "sandbox_outputs_and_approved_clients" {
  command = apply
  variables {
    environment               = "sandbox"
    instance_class            = "db.t4g.micro"
    allocated_storage         = 20
    engine_version            = "17"
    backup_retention_period   = 2
    maintenance_window        = "sun:23:45-mon:00:30"
    client_security_group_ids = { account = "sg-00000001", rental = "sg-00000002" }
  }

  override_resource {
    target = aws_db_instance.this
    values = {
      arn     = "arn:aws:rds:ap-southeast-2:111111111111:db:moduta-sandbox-postgres"
      address = "postgres.example.invalid"
    }
  }

  override_resource {
    target = aws_security_group.this
    values = { id = "sg-00000003" }
  }

  assert {
    condition = (
      output.arn == "arn:aws:rds:ap-southeast-2:111111111111:db:moduta-sandbox-postgres" &&
      output.address == "postgres.example.invalid" &&
      output.port == 5432 && output.security_group_id == "sg-00000003" &&
      one(aws_db_instance.this.vpc_security_group_ids) == output.security_group_id &&
      tomap(output.client_security_group_ids) == var.client_security_group_ids &&
      alltrue([for name, rule in aws_vpc_security_group_ingress_rule.client : (
        rule.security_group_id == output.security_group_id &&
        rule.referenced_security_group_id == var.client_security_group_ids[name] &&
        rule.ip_protocol == "tcp" && rule.from_port == 5432 && rule.to_port == 5432 &&
        rule.cidr_ipv4 == null && rule.cidr_ipv6 == null && rule.prefix_list_id == null
      )])
    )
    error_message = "승인한 애플리케이션 SG에서 전용 SG의 TCP 5432 포트만 허용하세요."
  }

  assert {
    condition = (
      output.identifier == "moduta-sandbox-postgres" &&
      aws_db_instance.this.instance_class == "db.t4g.micro" && aws_db_instance.this.allocated_storage == 20 &&
      aws_db_instance.this.engine_version == "17" && aws_db_parameter_group.this.family == "postgres17" &&
      aws_db_instance.this.backup_retention_period == 2 &&
      aws_db_instance.this.maintenance_window == "sun:23:45-mon:00:30" &&
      aws_db_instance.this.final_snapshot_identifier == "moduta-sandbox-postgres-final-${terraform_data.snapshot_generation.id}" &&
      can(regex("^moduta-sandbox-postgres-final-[a-f0-9-]{36}$", aws_db_instance.this.final_snapshot_identifier))
    )
    error_message = "sandbox 사양과 백업 일정을 반영하고 구축 회차마다 고정된 최종 스냅샷 이름을 사용하세요."
  }
}

run "reject_unsupported_major" {
  command = plan
  variables {
    engine_version = "13"
  }
  expect_failures = [var.engine_version]
}

run "reject_unmatched_family" {
  command = plan
  variables {
    engine_version = "16.2"
  }
  expect_failures = [var.engine_version]
}

run "reject_unapproved_instance" {
  command = plan
  variables {
    instance_class = "db.r6g.large"
  }
  expect_failures = [var.instance_class]
}

run "reject_over_budget_storage" {
  command = plan
  variables {
    allocated_storage = 51
  }
  expect_failures = [var.allocated_storage]
}

run "reject_disabled_backups" {
  command = plan
  variables {
    backup_retention_period = 0
  }
  expect_failures = [var.backup_retention_period]
}

run "reject_fractional_retention" {
  command = plan
  variables {
    backup_retention_period = 1.5
  }
  expect_failures = [var.backup_retention_period]
}

run "reject_invalid_maintenance" {
  command = plan
  variables {
    maintenance_window = "sun:25:00-sun:26:00"
  }
  expect_failures = [var.maintenance_window]
}

run "reject_short_maintenance" {
  command = plan
  variables {
    maintenance_window = "fri:23:50-sat:00:10"
  }
  expect_failures = [var.maintenance_window]
}

run "reject_duplicate_subnet" {
  command = plan
  variables {
    data_subnet_ids = ["subnet-00000001", "subnet-00000001"]
  }
  expect_failures = [var.data_subnet_ids]
}

run "reject_cidr_as_client" {
  command = plan
  variables {
    client_security_group_ids = { public = "0.0.0.0/0" }
  }
  expect_failures = [var.client_security_group_ids]
}

run "reject_duplicate_client" {
  command = plan
  variables {
    client_security_group_ids = { first = "sg-00000001", second = "sg-00000001" }
  }
  expect_failures = [var.client_security_group_ids]
}

run "rotate_final_snapshot_before_next_deletion" {
  command = plan
  variables {
    snapshot_generation = 2
  }

  assert {
    condition = (
      terraform_data.snapshot_generation.triggers_replace == 2 &&
      aws_db_instance.this.deletion_protection && !aws_db_instance.this.skip_final_snapshot
    )
    error_message = "회차 변경은 스냅샷 이름을 만드는 리소스에만 전달하고 DB 보호 설정을 유지하세요."
  }
}

run "reject_fractional_snapshot_generation" {
  command = plan
  variables {
    snapshot_generation = 1.5
  }
  expect_failures = [var.snapshot_generation]
}

run "reject_maintenance_without_daily_backup_slot" {
  command = plan
  variables {
    maintenance_window = "sun:23:45-mon:23:16"
  }
  expect_failures = [var.maintenance_window]
}

run "reject_seoul_backup_block" {
  command = plan
  variables {
    environment        = "demo"
    maintenance_window = "sun:13:00-sun:21:00"
  }
  expect_failures = [aws_db_instance.this]
}

run "reject_sydney_backup_block" {
  command = plan
  variables {
    environment        = "sandbox"
    maintenance_window = "sun:12:00-sun:20:00"
  }
  expect_failures = [aws_db_instance.this]
}

run "reject_fragmented_backup_slot" {
  command = plan
  variables {
    environment        = "demo"
    maintenance_window = "sun:13:15-sun:20:45"
  }
  expect_failures = [aws_db_instance.this]
}

run "allow_thirty_minute_slot" {
  command = plan
  variables {
    environment        = "demo"
    maintenance_window = "sun:13:30-sun:21:00"
  }
  assert {
    condition     = local.backup_minutes == 30 && aws_db_instance.this.maintenance_window == var.maintenance_window
    error_message = "연속 30분을 남긴 경계값을 허용하세요."
  }
}

run "allow_sydney_week_boundary" {
  command = plan
  variables {
    environment        = "sandbox"
    maintenance_window = "sun:21:00-mon:19:30"
  }
  assert {
    condition     = local.backup_minutes == 30 && aws_db_instance.this.maintenance_window == var.maintenance_window
    error_message = "연속 30분을 남긴 경계값을 허용하세요."
  }
}

run "reject_short_sydney_week_boundary" {
  command = plan
  variables {
    environment        = "sandbox"
    maintenance_window = "sun:21:00-mon:19:31"
  }
  expect_failures = [aws_db_instance.this]
}
