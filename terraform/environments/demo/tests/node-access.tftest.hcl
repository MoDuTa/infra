mock_provider "aws" {
  source = "../../modules/kafka/tests"
}

variables {
  aws_account_id     = "000000000000"
  vpc_cidr           = "10.42.0.0/16"
  availability_zones = ["ap-northeast-2a", "ap-northeast-2c"]
  eks = {
    create_roles               = true
    admin_role_arn             = "arn:aws:iam::000000000000:role/ops/installer"
    operator_security_group_id = "sg-00000001"
  }
  rds   = { engine_version = "16", client_security_group_ids = { billing = "sg-00000005" } }
  redis = { engine_version = "7.1", user_group_id = "demo-sessions" }
  kafka = { ami_id = "ami-00000000000000001" }
}

# 모의 apply에 필요한 VPC, 역할, AWS가 반환하는 ASG 이름과 전용 SG ID만 고정한다.
override_module {
  target = module.network
  outputs = {
    vpc_id              = "vpc-00000001"
    workload_subnet_ids = ["subnet-00000001", "subnet-00000002"]
    data_subnet_ids     = ["subnet-00000003", "subnet-00000004"]
  }
}
override_module {
  target = module.iam[0]
  outputs = {
    role_arns = {
      cluster = "arn:aws:iam::000000000000:role/cluster"
      node    = "arn:aws:iam::000000000000:role/node"
      cni     = "arn:aws:iam::000000000000:role/cni"
    }
  }
}
override_resource {
  target = module.eks[0].aws_eks_node_group.this
  values = {
    resources = [{ autoscaling_groups = [{ name = "mock-workers" }], remote_access_security_group_id = "" }]
  }
}
override_resource {
  target = module.eks[0].aws_security_group.node_data["central"]
  values = { id = "sg-00000011" }
}
override_resource {
  target = module.eks[0].aws_security_group.node_data["daejeon"]
  values = { id = "sg-00000012" }
}

run "manual_only_by_default" {
  command = apply
  assert {
    condition = (
      length(var.node_data_access) == 0 && length(output.eks.node_security_group_ids) == 0 &&
      output.rds.client_security_group_ids == { billing = "sg-00000005" } &&
      length(output.redis.client_security_group_ids) == 0 && length(output.kafka.client_security_group_ids) == 0
    )
    error_message = "demo 기본 정책에서는 기존 수동 SG만 유지하세요."
  }
}

run "attach_before_grant" {
  command = apply
  variables {
    node_data_access = { central = [], daejeon = [] }
  }
  assert {
    condition = (
      output.eks.node_security_group_ids == { central = "sg-00000011", daejeon = "sg-00000012" } &&
      output.rds.client_security_group_ids == { billing = "sg-00000005" } &&
      length(output.redis.client_security_group_ids) == 0 && length(output.kafka.client_security_group_ids) == 0
    )
    error_message = "워커 SG만 연결하는 준비 단계에서 데이터 서비스 수신 규칙을 열지 마세요."
  }
}

run "grant_node_access" {
  command = apply
  variables {
    node_data_access = { central = ["rds", "redis"], daejeon = ["rds", "kafka"] }
  }
  assert {
    condition = (
      output.eks.node_security_group_ids == run.attach_before_grant.eks.node_security_group_ids &&
      output.rds.client_security_group_ids == { billing = "sg-00000005", eks-node-central = "sg-00000011", eks-node-daejeon = "sg-00000012" } &&
      output.redis.client_security_group_ids == { eks-node-central = "sg-00000011" } &&
      output.kafka.client_security_group_ids == { eks-node-daejeon = "sg-00000012" } &&
      output.rds.port == 5432 && output.redis.port == 6379 && output.kafka.client_port == 9092 &&
      output.kafka.instance_type == "t3.medium" && output.kafka.volume_size == 30 &&
      local.aws_region == "ap-northeast-2" && length(output.eks.node_groups) == 5
    )
    error_message = "각 승인 조합과 수동 SG를 목적지별 포트에만 연결하고 demo 사양을 유지하세요."
  }
}

run "revoke_before_detach" {
  command = apply
  variables {
    node_data_access = { central = [], daejeon = [] }
  }
  assert {
    condition = (
      output.eks.node_security_group_ids == run.grant_node_access.eks.node_security_group_ids &&
      output.rds.client_security_group_ids == { billing = "sg-00000005" } &&
      length(output.redis.client_security_group_ids) == 0 && length(output.kafka.client_security_group_ids) == 0
    )
    error_message = "빈 집합은 전용 SG 연결을 보존하고 노드 접근 규칙만 회수해야 합니다."
  }
}

run "detach_unused_groups" {
  command = apply
  assert {
    condition = (
      length(output.eks.node_security_group_ids) == 0 && length(output.eks.node_groups) == 5 &&
      output.rds.client_security_group_ids == { billing = "sg-00000005" } &&
      length(output.redis.client_security_group_ids) == 0 && length(output.kafka.client_security_group_ids) == 0 &&
      output.rds.arn == run.manual_only_by_default.rds.arn &&
      output.redis.arn == run.manual_only_by_default.redis.arn &&
      output.kafka.instance_id == run.manual_only_by_default.kafka.instance_id &&
      output.kafka.volume_id == run.manual_only_by_default.kafka.volume_id
    )
    error_message = "역할 키 제거 후 데이터 자원과 수동 클라이언트는 남아야 합니다."
  }
}
