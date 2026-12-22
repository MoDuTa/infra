mock_provider "aws" {}

variables {
  aws_account_id     = "000000000000"
  vpc_cidr           = "10.42.0.0/16"
  availability_zones = ["ap-northeast-2a", "ap-northeast-2c"]
}

run "network_only_without_data" {
  command = plan
  assert {
    condition = (
      var.rds == null && var.redis == null && length(module.rds) == 0 && length(module.redis) == 0 &&
      output.rds == null && output.redis == null &&
      length(module.iam) == 0 && output.eks == null && output.ecr == null && output.model_s3 == null &&
      local.aws_region == "ap-northeast-2" && module.network.nat_gateway_count == 2
    )
    error_message = "demo 기본값은 기존 리전의 네트워크만 유지해야 합니다."
  }
}

run "postgres_only" {
  command = plan
  variables {
    rds = { engine_version = "16" }
  }

  assert {
    condition = (
      output.rds.identifier == "moduta-demo-postgres" && output.rds.port == 5432 &&
      var.rds.instance_class == "db.t4g.medium" && var.rds.allocated_storage == 50 &&
      length(output.rds.client_security_group_ids) == 0 && output.redis == null &&
      output.eks == null && length(module.iam) == 0 && output.ecr == null && output.model_s3 == null
    )
    error_message = "RDS 단독 구성은 환경 사양을 적용하고 수신을 차단하세요."
  }
}

run "redis_only" {
  command = plan
  variables {
    redis = { engine_version = "7.1", user_group_id = "demo-sessions" }
  }

  assert {
    condition = (
      output.redis.replication_group_id == "moduta-demo-redis" && output.redis.port == 6379 &&
      var.redis.node_type == "cache.t4g.micro" && output.redis.transit_encryption_enabled &&
      length(output.redis.client_security_group_ids) == 0 && output.rds == null &&
      output.eks == null && length(module.iam) == 0 && output.ecr == null && output.model_s3 == null
    )
    error_message = "Redis 단독 구성은 전송 암호화를 강제하고 수신을 차단하세요."
  }
}

run "independent_clients_without_eks" {
  command = plan
  variables {
    rds   = { engine_version = "16", client_security_group_ids = { rental = "sg-00000002" } }
    redis = { engine_version = "7.1", user_group_id = "demo-sessions", client_security_group_ids = { gateway = "sg-00000003" } }
  }

  assert {
    condition = (
      output.rds.client_security_group_ids == { rental = "sg-00000002" } &&
      output.redis.client_security_group_ids == { gateway = "sg-00000003" } &&
      output.eks == null && length(module.iam) == 0 && output.ecr == null && output.model_s3 == null &&
      module.network.nat_gateway_count == 2
    )
    error_message = "서로 다른 서비스의 접근 승인 목록을 섞거나 다른 모듈을 켜지 마세요."
  }
}

run "eks_does_not_grant_data_access" {
  command = plan
  variables {
    eks = {
      create_roles               = true
      admin_role_arn             = "arn:aws:iam::000000000000:role/ops/installer"
      operator_security_group_id = "sg-00000001"
    }
    rds   = { engine_version = "16" }
    redis = { engine_version = "7.1", user_group_id = "demo-sessions" }
  }

  assert {
    condition = (
      output.eks.cluster_name == "moduta-demo" && length(output.eks.node_groups) == 5 &&
      length(module.iam[0].managed_role_names) == 3 && output.ecr == null && output.model_s3 == null &&
      length(output.rds.client_security_group_ids) == 0 && length(output.redis.client_security_group_ids) == 0
    )
    error_message = "공유 EKS 보안 그룹에 데이터 접근을 자동으로 허용하지 마세요."
  }
}

run "all_modules" {
  command = plan
  variables {
    eks = {
      create_roles               = true
      admin_role_arn             = "arn:aws:iam::000000000000:role/ops/installer"
      operator_security_group_id = "sg-00000001"
    }
    ecr = { services = ["account"] }
    model_s3 = {
      bucket_suffix  = "mockstore01"
      model_prefixes = { mileage = "models/mileage/" }
    }
    rds   = { engine_version = "16", client_security_group_ids = { account = "sg-00000004" } }
    redis = { engine_version = "7.1", user_group_id = "demo-sessions" }
  }

  assert {
    condition = (
      output.eks.cluster_name == "moduta-demo" && length(output.eks.node_groups) == 5 &&
      length(module.iam[0].managed_role_names) == 3 &&
      output.ecr.repositories["account"].name == "moduta/demo/account" &&
      output.model_s3.bucket_name == "moduta-demo-models-mockstore01" &&
      output.rds.db_subnet_group_name == "moduta-demo-postgres" &&
      output.redis.subnet_group_name == "moduta-demo-redis" &&
      output.rds.client_security_group_ids == { account = "sg-00000004" } &&
      length(output.redis.client_security_group_ids) == 0 &&
      module.network.nat_gateway_count == 2 && local.aws_region == "ap-northeast-2"
    )
    error_message = "전체 모듈 조합에서 기존 환경을 유지하고 Account의 DB 승인만 반영하세요."
  }

  assert {
    condition = (
      toset(keys(output.rds)) == toset([
        "identifier", "arn", "address", "port", "db_name", "db_subnet_group_name", "security_group_id", "client_security_group_ids"
      ]) &&
      toset(keys(output.redis)) == toset([
        "replication_group_id", "arn", "primary_endpoint_address", "port", "subnet_group_name",
        "transit_encryption_enabled", "security_group_id", "client_security_group_ids"
      ])
    )
    error_message = "인증 정보가 추가로 출력되지 않도록 허용한 데이터 계층 출력만 노출하세요."
  }
}

run "reject_missing_user_group" {
  command = plan
  variables {
    redis = { engine_version = "7.1" }
  }
  expect_failures = [var.redis]
}

run "reject_blank_user_group" {
  command = plan
  variables {
    redis = { engine_version = "7.1", user_group_id = " " }
  }
  expect_failures = [var.redis]
}
