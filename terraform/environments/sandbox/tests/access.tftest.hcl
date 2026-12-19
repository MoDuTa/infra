mock_provider "aws" {}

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
}

# 공용 SG를 고정해 서비스 이름으로 위장한 입력도 계획 단계에서 검사한다.
override_module {
  target  = module.eks[0]
  outputs = { cluster_security_group_id = "sg-00000099" }
}

run "reject_cluster_sg_for_postgres" {
  command = plan
  variables {
    rds = { engine_version = "16", instance_class = "db.t4g.micro", allocated_storage = 20, client_security_group_ids = { rental = "sg-00000099" } }
  }
  expect_failures = [var.rds]
}

run "reject_cluster_sg_for_redis" {
  command = plan
  variables {
    redis = { engine_version = "7.1", node_type = "cache.t3.micro", user_group_id = "sandbox-sessions", client_security_group_ids = { gateway = "sg-00000099" } }
  }
  expect_failures = [var.redis]
}

run "allow_dedicated_clients_with_eks" {
  command = plan
  variables {
    rds   = { engine_version = "16", instance_class = "db.t4g.micro", allocated_storage = 20, client_security_group_ids = { rental = "sg-00000002" } }
    redis = { engine_version = "7.1", node_type = "cache.t3.micro", user_group_id = "sandbox-sessions", client_security_group_ids = { gateway = "sg-00000003" } }
  }
  assert {
    condition = (
      output.eks.cluster_security_group_id == "sg-00000099" &&
      output.rds.client_security_group_ids == { rental = "sg-00000002" } && output.rds.port == 5432 &&
      output.redis.client_security_group_ids == { gateway = "sg-00000003" } && output.redis.port == 6379
    )
    error_message = "EKS 공용 SG를 제외하고 서비스별로 승인한 전용 SG만 허용하세요."
  }
}
