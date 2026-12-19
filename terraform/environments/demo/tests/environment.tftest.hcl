mock_provider "aws" {}

variables {
  aws_account_id     = "000000000000"
  vpc_cidr           = "10.42.0.0/16"
  availability_zones = ["ap-northeast-2a", "ap-northeast-2c"]
}

run "network_only_by_default" {
  command = plan

  assert {
    condition     = local.aws_region == "ap-northeast-2" && var.eks == null
    error_message = "환경 리전과 비활성 기본값을 확인하세요."
  }
  assert {
    condition     = length(module.iam) == 0 && length(module.eks) == 0 && output.eks == null
    error_message = "승인된 입력이 없으면 IAM과 EKS를 생성할 수 없습니다."
  }
  assert {
    condition     = module.network.nat_gateway_count == 1
    error_message = "demo NAT Gateway 한 대를 유지하세요."
  }
}

run "enabled_demo" {
  command = plan
  variables {
    eks = {
      create_roles               = true
      admin_role_arn             = "arn:aws:iam::000000000000:role/ops/installer"
      operator_security_group_id = "sg-00000001"
    }
  }
  assert {
    condition = (
      length(module.iam) == 1 && length(module.iam[0].managed_role_names) == 3 &&
      length(module.eks) == 1 && output.eks.cluster_name == "moduta-demo" &&
      length(output.eks.node_groups) == 5 && !contains(keys(output.eks.node_groups), "kafka") &&
      sum([for g in values(output.eks.node_groups) : g.desired_size]) == 5 &&
      sum([for g in values(output.eks.node_groups) : g.max_size]) == 10 &&
      module.network.nat_gateway_count == 1
    )
    error_message = "demo는 클러스터 한 개와 워커 기본 5대, 최대 10대를 구성해야 합니다."
  }
}

run "demo_with_supplied_roles" {
  command = plan
  variables {
    eks = {
      create_roles               = false
      admin_role_arn             = "arn:aws:iam::000000000000:role/ops/installer"
      operator_security_group_id = "sg-00000001"
      existing_role_arns = {
        cluster = "arn:aws:iam::000000000000:role/bootcamp/cluster"
        node    = "arn:aws:iam::000000000000:role/bootcamp/node"
        cni     = "arn:aws:iam::000000000000:role/bootcamp/cni"
      }
    }
  }
  assert {
    condition = (
      length(module.iam[0].managed_role_names) == 0 &&
      tomap(module.iam[0].role_arns) == tomap(var.eks.existing_role_arns) &&
      output.eks.cluster_name == "moduta-demo" && length(output.eks.node_groups) == 5
    )
    error_message = "외부에서 제공한 역할을 그대로 사용해야 합니다."
  }
}

run "reject_other_environment_zones" {
  command = plan
  variables {
    availability_zones = ["ap-southeast-2a", "ap-southeast-2c"]
  }
  expect_failures = [var.availability_zones]
}
