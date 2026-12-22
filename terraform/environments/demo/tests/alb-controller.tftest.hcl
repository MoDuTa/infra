mock_provider "aws" {
  source = "../../modules/kafka/tests"
}

variables {
  aws_account_id     = "000000000000"
  vpc_cidr           = "10.42.0.0/16"
  availability_zones = ["ap-northeast-2c", "ap-northeast-2a"]
  eks = {
    create_roles               = true
    admin_role_arn             = "arn:aws:iam::000000000000:role/ops/installer"
    operator_security_group_id = "sg-00000001"
  }
}

run "controller_is_opt_in" {
  command = plan
  assert {
    condition = (
      output.alb_controller == null && length(module.alb_controller) == 0 &&
      output.eks.alb_target_security_group_id == null && length(module.iam[0].managed_role_names) == 3
    )
    error_message = "기존 EKS 구성에 Controller를 자동 추가할 수 없습니다."
  }
}

run "reject_controller_without_cluster" {
  command = plan
  variables {
    eks            = null
    alb_controller = { create_role = true }
  }
  expect_failures = [var.alb_controller]
}

run "reject_missing_controller_role" {
  command = plan
  variables {
    alb_controller = {}
  }
  expect_failures = [var.alb_controller]
}

run "reject_dual_controller_roles" {
  command = plan
  variables {
    alb_controller = { create_role = true, existing_role_arn = "arn:aws:iam::000000000000:role/lbc" }
  }
  expect_failures = [var.alb_controller]
}

run "reject_admin_as_controller" {
  command = plan
  variables {
    alb_controller = { existing_role_arn = "arn:aws:iam::000000000000:role/ops/INSTALLER" }
  }
  expect_failures = [var.alb_controller]
}

run "reject_managed_worker_as_controller" {
  command = plan
  variables {
    alb_controller = { existing_role_arn = "arn:aws:iam::000000000000:role/moduta-demo-eks-node" }
  }
  expect_failures = [var.alb_controller]
}

run "reject_controller_name_collision_with_existing_cni" {
  command = plan
  variables {
    eks = {
      create_roles               = false
      admin_role_arn             = "arn:aws:iam::000000000000:role/ops/installer"
      operator_security_group_id = "sg-00000001"
      existing_role_arns = {
        cluster = "arn:aws:iam::000000000000:role/cluster"
        node    = "arn:aws:iam::000000000000:role/node"
        cni     = "arn:aws:iam::000000000000:role/ops/moduta-demo-alb-controller"
      }
    }
    alb_controller = { create_role = true }
  }
  expect_failures = [var.alb_controller]
}

run "plan_controller_before_sg_ids_exist" {
  command = plan
  variables {
    alb_controller = { create_role = true }
  }
  assert {
    condition = (
      length(module.alb_controller) == 1 && length(module.iam[0].managed_role_names) == 3 &&
      length(output.eks.node_groups) == 5 && module.network.nat_gateway_count == 2 &&
      module.network.s3_gateway_endpoint_count == 1 && length(var.node_data_access) == 0 &&
      output.rds == null && output.kafka == null && output.redis == null
    )
    error_message = "신규 SG ID가 정해지기 전에도 기본 네트워크와 EKS를 유지하며 별도의 Controller를 계획할 수 있어야 합니다."
  }
}

run "render_contract_with_existing_role" {
  command = apply
  variables {
    eks = {
      create_roles               = false
      admin_role_arn             = "arn:aws:iam::000000000000:role/ops/installer"
      operator_security_group_id = "sg-00000001"
      existing_role_arns = {
        cluster = "arn:aws:iam::000000000000:role/cluster"
        node    = "arn:aws:iam::000000000000:role/node"
        cni     = "arn:aws:iam::000000000000:role/cni"
      }
    }
    alb_controller = { existing_role_arn = "arn:aws:iam::000000000000:role/ops/lbc" }
    rds            = { engine_version = "16" }
    redis          = { engine_version = "7.1", user_group_id = "demo-sessions" }
    kafka          = { ami_id = "ami-00000000000000001" }
  }
  override_module {
    target = module.network
    outputs = {
      vpc_id              = "vpc-00000001"
      workload_subnet_ids = ["subnet-00000002", "subnet-00000001"]
      data_subnet_ids     = ["subnet-00000003", "subnet-00000004"]
    }
  }
  override_resource {
    target = module.eks[0].aws_eks_node_group.this
    values = {
      resources = [{ autoscaling_groups = [{ name = "mock-workers" }], remote_access_security_group_id = "" }]
    }
  }
  override_resource {
    target = module.eks[0].aws_security_group.alb_target[0]
    values = { id = "sg-00000021" }
  }
  assert {
    condition = (
      length(module.iam[0].managed_role_names) == 0 &&
      output.alb_controller.cluster_name == "moduta-demo" && output.alb_controller.region == "ap-northeast-2" &&
      output.alb_controller.role_arn == var.alb_controller.existing_role_arn &&
      output.alb_controller.vpc_id == output.vpc_id && output.alb_controller.workload_subnet_ids == output.workload_subnet_ids &&
      output.alb_controller.security_group_id == module.alb_controller[0].security_group_id &&
      output.alb_controller.security_group_id != output.eks.alb_target_security_group_id &&
      length(output.eks.node_security_group_ids) == 0 && length(output.rds.client_security_group_ids) == 0 &&
      length(output.redis.client_security_group_ids) == 0 && length(output.kafka.client_security_group_ids) == 0
    )
    error_message = "렌더링 계약은 기존 전용 역할, 중앙 대상과 분리된 ALB SG, 두 워크로드 서브넷만 사용하고 데이터 서비스 접근은 열지 않습니다."
  }
}
