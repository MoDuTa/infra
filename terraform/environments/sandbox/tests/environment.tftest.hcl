mock_provider "aws" {}

variables {
  aws_account_id     = "111111111111"
  vpc_cidr           = "10.42.0.0/16"
  availability_zones = ["ap-southeast-2a", "ap-southeast-2c"]
}

run "network_only_by_default" {
  command = plan

  assert {
    condition     = local.aws_region == "ap-southeast-2" && var.eks == null && !var.workload_egress_verified
    error_message = "환경 리전과 비활성 기본값을 확인하세요."
  }
  assert {
    condition     = length(module.iam) == 0 && length(module.eks) == 0 && output.eks == null
    error_message = "승인된 입력이 없으면 IAM과 EKS를 생성할 수 없습니다."
  }
  assert {
    condition = (
      module.network.nat_gateway_count == 0 && module.network.s3_gateway_endpoint_count == 0 &&
      output.model_s3 == null && output.ecr == null && length(var.node_data_access) == 0
    )
    error_message = "sandbox 기본 구성은 NAT와 S3 Gateway Endpoint를 만들거나 저장소·노드 접근을 활성화하지 않습니다."
  }
}

run "reject_missing_egress" {
  command = plan
  variables {
    eks = {
      create_roles               = true
      admin_role_arn             = "arn:aws:iam::111111111111:role/ops/installer"
      operator_security_group_id = "sg-00000001"
    }
  }
  expect_failures = [var.eks]
}

run "verified_network_only" {
  command = plan
  variables {
    workload_egress_verified = true
    eks = {
      create_roles               = true
      admin_role_arn             = "arn:aws:iam::111111111111:role/ops/installer"
      operator_security_group_id = "sg-00000001"
    }
  }
  assert {
    condition = (
      module.network.nat_gateway_count == 0 && module.network.s3_gateway_endpoint_count == 0 &&
      output.eks.cluster_name == "moduta-sandbox" &&
      length(module.iam[0].managed_role_names) == 3
    )
    error_message = "경로 검증 후에도 sandbox 이름을 유지하고 NAT와 S3 Gateway Endpoint를 추가하지 마세요."
  }
}

run "reject_other_environment_zones" {
  command = plan
  variables {
    availability_zones = ["ap-northeast-2a", "ap-northeast-2c"]
  }
  expect_failures = [var.availability_zones]
}
