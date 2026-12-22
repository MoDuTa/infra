mock_provider "aws" {}

variables {
  environment     = "demo"
  vpc_id          = "vpc-00000001"
  data_subnet_ids = ["subnet-00000001", "subnet-00000002"]
  engine_version  = "7.1"
  node_type       = "cache.t4g.micro"
  user_group_id   = "demo-sessions"
}

run "demo_one_authenticated_primary" {
  command = plan

  assert {
    condition = (
      output.replication_group_id == "moduta-demo-redis" &&
      aws_elasticache_replication_group.this.engine == "redis" &&
      aws_elasticache_replication_group.this.engine_version == "7.1" &&
      aws_elasticache_replication_group.this.node_type == "cache.t4g.micro" &&
      aws_elasticache_replication_group.this.parameter_group_name == aws_elasticache_parameter_group.this.name &&
      aws_elasticache_replication_group.this.cluster_mode == "disabled" &&
      aws_elasticache_replication_group.this.num_node_groups == 1 &&
      aws_elasticache_replication_group.this.replicas_per_node_group == 0 &&
      !aws_elasticache_replication_group.this.multi_az_enabled &&
      !aws_elasticache_replication_group.this.automatic_failover_enabled
    )
    error_message = "Redis OSS Primary 한 대를 복제본과 자동 장애 전환 없이 구성하세요."
  }

  assert {
    condition = (
      aws_elasticache_replication_group.this.at_rest_encryption_enabled &&
      output.transit_encryption_enabled && aws_elasticache_replication_group.this.transit_encryption_mode == "required" &&
      one(aws_elasticache_replication_group.this.user_group_ids) == var.user_group_id &&
      aws_elasticache_replication_group.this.auth_token == null
    )
    error_message = "저장 암호화와 필수 TLS를 켜고 외부 RBAC 그룹만 연결하세요."
  }

  assert {
    condition = (
      output.subnet_group_name == "moduta-demo-redis" &&
      output.subnet_group_name == aws_elasticache_subnet_group.this.name &&
      aws_elasticache_subnet_group.this.subnet_ids == toset(var.data_subnet_ids) &&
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
    node_type                 = "cache.t3.micro"
    engine_version            = "7.0"
    user_group_id             = "sandbox-sessions"
    client_security_group_ids = { account = "sg-00000001", gateway = "sg-00000002" }
  }

  override_resource {
    target = aws_elasticache_replication_group.this
    values = {
      arn                      = "arn:aws:elasticache:ap-southeast-2:111111111111:replicationgroup:moduta-sandbox-redis"
      primary_endpoint_address = "redis.example.invalid"
    }
  }

  override_resource {
    target = aws_security_group.this
    values = { id = "sg-00000003" }
  }

  assert {
    condition = (
      output.arn == "arn:aws:elasticache:ap-southeast-2:111111111111:replicationgroup:moduta-sandbox-redis" &&
      output.primary_endpoint_address == "redis.example.invalid" &&
      output.port == 6379 && output.security_group_id == "sg-00000003" &&
      one(aws_elasticache_replication_group.this.security_group_ids) == output.security_group_id &&
      tomap(output.client_security_group_ids) == var.client_security_group_ids &&
      alltrue([for name, rule in aws_vpc_security_group_ingress_rule.client : (
        rule.security_group_id == output.security_group_id &&
        rule.referenced_security_group_id == var.client_security_group_ids[name] &&
        rule.ip_protocol == "tcp" && rule.from_port == 6379 && rule.to_port == 6379 &&
        rule.cidr_ipv4 == null && rule.cidr_ipv6 == null && rule.prefix_list_id == null
      )])
    )
    error_message = "승인한 애플리케이션 SG에서 전용 SG의 TCP 6379 포트만 허용하세요."
  }

  assert {
    condition = (
      output.replication_group_id == "moduta-sandbox-redis" &&
      aws_elasticache_replication_group.this.node_type == "cache.t3.micro" &&
      aws_elasticache_replication_group.this.engine_version == "7.0" &&
      one(aws_elasticache_replication_group.this.user_group_ids) == "sandbox-sessions"
    )
    error_message = "sandbox 모의 입력의 Redis 이름, 버전, 노드 유형과 사용자 그룹을 확인하세요."
  }
}

run "reject_incompatible_engine" {
  command = plan
  variables {
    engine_version = "6.2"
  }
  expect_failures = [var.engine_version]
}

run "reject_unapproved_node" {
  command = plan
  variables {
    node_type = "cache.t4g.small"
  }
  expect_failures = [var.node_type]
}

run "reject_empty_group" {
  command = plan
  variables {
    user_group_id = ""
  }
  expect_failures = [var.user_group_id]
}

run "reject_malformed_group" {
  command = plan
  variables {
    user_group_id = "1 invalid"
  }
  expect_failures = [var.user_group_id]
}

run "reject_consecutive_hyphens" {
  command = plan
  variables {
    user_group_id = "group--one"
  }
  expect_failures = [var.user_group_id]
}

run "reject_long_group" {
  command = plan
  variables {
    user_group_id = "group012345678901234567890123456789012345"
  }
  expect_failures = [var.user_group_id]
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

run "protect_sessions_and_rate_limits_from_eviction" {
  command = plan

  assert {
    condition = (
      aws_elasticache_parameter_group.this.name == "moduta-demo-redis" &&
      aws_elasticache_parameter_group.this.family == "redis7" &&
      one(aws_elasticache_parameter_group.this.parameter).name == "maxmemory-policy" &&
      one(aws_elasticache_parameter_group.this.parameter).value == "noeviction" &&
      aws_elasticache_replication_group.this.parameter_group_name == aws_elasticache_parameter_group.this.name
    )
    error_message = "복제 그룹은 TTL 만료 전 세션과 카운터를 축출하지 않는 전용 redis7 파라미터 그룹을 사용해야 합니다."
  }
}
