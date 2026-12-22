mock_provider "aws" {
  source = "../../modules/kafka/tests"
}

variables {
  aws_account_id           = "111111111111"
  vpc_cidr                 = "10.42.0.0/16"
  availability_zones       = ["ap-southeast-2a", "ap-southeast-2c"]
  workload_egress_verified = true
  eks = {
    create_roles               = true
    admin_role_arn             = "arn:aws:iam::111111111111:role/ops/installer"
    operator_security_group_id = "sg-00000001"
  }
  rds   = { engine_version = "16", instance_class = "db.t4g.micro", allocated_storage = 20 }
  redis = { engine_version = "7.1", node_type = "cache.t3.micro", user_group_id = "sandbox-sessions" }
  kafka = { ami_id = "ami-00000000000000001", instance_type = "t3.small", volume_size = 20 }
}

run "no_node_access_by_default" {
  command = plan
  assert {
    condition = (
      length(var.node_data_access) == 0 && length(output.eks.node_security_group_ids) == 0 &&
      length(output.rds.client_security_group_ids) == 0 &&
      length(output.redis.client_security_group_ids) == 0 &&
      length(output.kafka.client_security_group_ids) == 0
    )
    error_message = "sandbox에서 EKS와 세 서비스를 켜도 노드 SG나 데이터 접근 규칙이 생기면 안 됩니다."
  }
}

run "known_rule_keys_before_sg_creation" {
  command = plan
  variables {
    node_data_access = { central = ["rds"], seoul = ["redis"], daejeon = ["kafka"] }
  }
  assert {
    condition = (
      local.aws_region == "ap-southeast-2" && module.network.nat_gateway_count == 0 &&
      output.kafka.instance_type == "t3.small" && output.kafka.volume_size == 20 &&
      toset(keys(output.eks.node_security_group_ids)) == toset(["central", "seoul", "daejeon"]) &&
      keys(output.rds.client_security_group_ids) == ["eks-node-central"] &&
      keys(output.redis.client_security_group_ids) == ["eks-node-seoul"] &&
      keys(output.kafka.client_security_group_ids) == ["eks-node-daejeon"]
    )
    error_message = "SG ID가 미정이어도 승인된 출발지의 규칙 키만 계획하고 sandbox 네트워크와 Kafka 사양을 유지하세요."
  }
}

run "dedicated_source_with_manual_client" {
  command = plan
  variables {
    node_data_access = { seoul = ["redis"] }
    redis = {
      engine_version            = "7.1"
      node_type                 = "cache.t3.micro"
      user_group_id             = "sandbox-sessions"
      client_security_group_ids = { gateway = "sg-00000005" }
    }
    kafka = null
  }
  override_module {
    target = module.eks[0]
    outputs = {
      cluster_security_group_id = "sg-00000099"
      node_security_group_ids   = { seoul = "sg-00000011" }
    }
  }
  assert {
    condition = (
      output.redis.client_security_group_ids == { gateway = "sg-00000005", eks-node-seoul = "sg-00000011" } &&
      output.redis.port == 6379 && length(output.rds.client_security_group_ids) == 0 &&
      output.kafka == null && length(module.kafka) == 0
    )
    error_message = "수동 SG와 서울 전용 SG만 Redis로 연결하고 비활성 Kafka를 참조하지 마세요."
  }
}
