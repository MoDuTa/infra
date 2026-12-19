mock_provider "aws" {
  source = "../../modules/kafka/tests"
}

variables {
  aws_account_id     = "111111111111"
  vpc_cidr           = "10.42.0.0/16"
  availability_zones = ["ap-southeast-2a", "ap-southeast-2c"]
}

run "kafka_disabled_by_default" {
  command = plan

  assert {
    condition = (
      var.kafka == null && length(module.kafka) == 0 && output.kafka == null &&
      local.aws_region == "ap-southeast-2" && module.network.nat_gateway_count == 0
    )
    error_message = "기본 Kafka 자원과 출력은 없고 기존 환경의 리전과 NAT 수를 유지해야 합니다."
  }
}

run "standalone_kafka" {
  command = plan

  variables {
    kafka = { ami_id = "ami-00000000000000001", instance_type = "t3.small", volume_size = 20 }
  }

  # VPC의 서로 다른 두 계층에 고정 ID를 부여해 실제 모듈 연결 위치를 비교한다.
  override_module {
    target = module.network
    outputs = {
      vpc_id              = "vpc-00000001"
      workload_subnet_ids = ["subnet-00000001", "subnet-00000002"]
      data_subnet_ids     = ["subnet-00000003", "subnet-00000004"]
    }
  }

  assert {
    condition = (
      length(module.kafka) == 1 && output.kafka.instance_type == "t3.small" &&
      output.kafka.volume_size == 20 && output.kafka.client_port == 9092 &&
      output.kafka.subnet_id == module.network.workload_subnet_ids[0] &&
      !contains(module.network.data_subnet_ids, output.kafka.subnet_id) &&
      length(output.kafka.client_security_group_ids) == 0 &&
      length(module.iam) == 0 && output.eks == null && output.ecr == null &&
      output.model_s3 == null && output.rds == null && output.redis == null
    )
    error_message = "Kafka 단독 활성화는 첫 워크로드 서브넷만 사용하고 다른 서비스를 켜지 않아야 합니다."
  }

  assert {
    condition = toset(keys(output.kafka)) == toset([
      "instance_id", "instance_type", "private_ip", "private_dns", "availability_zone", "subnet_id",
      "security_group_id", "client_security_group_ids", "client_port", "volume_id", "volume_size"
    ])
    error_message = "인증 정보를 제외한 Kafka 접속 대상과 스토리지 정보만 출력하세요."
  }
}

run "kafka_with_other_services" {
  command = plan
  variables {
    workload_egress_verified = true
    eks = {
      create_roles               = true
      admin_role_arn             = "arn:aws:iam::111111111111:role/ops/installer"
      operator_security_group_id = "sg-00000001"
    }
    ecr = { services = ["account"] }
    model_s3 = {
      bucket_suffix  = "mockstore01"
      model_prefixes = { mileage = "models/mileage/" }
    }
    rds   = { engine_version = "16", instance_class = "db.t4g.micro", allocated_storage = 20, client_security_group_ids = { account = "sg-00000004" } }
    redis = { engine_version = "7.1", node_type = "cache.t3.micro", user_group_id = "sandbox-sessions" }
    kafka = { ami_id = "ami-00000000000000001", instance_type = "t3.small", volume_size = 20, client_security_group_ids = { rental = "sg-00000005" } }
  }

  assert {
    condition = (
      module.network.nat_gateway_count == 0 &&
      output.eks.cluster_name == "moduta-sandbox" && length(output.eks.node_groups) == 5 &&
      !contains(keys(output.eks.node_groups), "kafka") && length(module.iam[0].managed_role_names) == 3 &&
      output.ecr != null && output.model_s3 != null && output.rds != null && output.redis != null &&
      length(module.kafka) == 1 && output.kafka.client_security_group_ids == { rental = "sg-00000005" }
    )
    error_message = "공유 Kafka는 EKS 워커·IAM과 별도로 한 대만 두고 승인 SG만 허용하세요."
  }
}

run "reject_eks_cluster_sg_for_kafka" {
  command = plan
  variables {
    workload_egress_verified = true
    eks = {
      create_roles               = true
      admin_role_arn             = "arn:aws:iam::111111111111:role/ops/installer"
      operator_security_group_id = "sg-00000001"
    }
    kafka = { ami_id = "ami-00000000000000001", instance_type = "t3.small", volume_size = 20, client_security_group_ids = { rental = "sg-00000099" } }
  }

  override_module {
    target  = module.eks[0]
    outputs = { cluster_security_group_id = "sg-00000099" }
  }
  expect_failures = [var.kafka]
}

run "reject_public_kafka" {
  command = plan
  variables {
    kafka = { ami_id = "ami-00000000000000001", instance_type = "t3.small", volume_size = 20, associate_public_ip_address = true }
  }
  expect_failures = [var.kafka]
}

run "reject_implicit_instance_type" {
  command = plan
  variables {
    kafka = { ami_id = "ami-00000000000000001", volume_size = 20 }
  }
  expect_failures = [var.kafka]
}

run "reject_implicit_volume_size" {
  command = plan
  variables {
    kafka = { ami_id = "ami-00000000000000001", instance_type = "t3.small" }
  }
  expect_failures = [var.kafka]
}
