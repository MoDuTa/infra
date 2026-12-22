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

# 두 삭제 시나리오는 같은 모의 상태에서 각각 접근을 허용한 뒤 시작한다.
# 회수까지 모의 적용하고 서비스 삭제는 별도 계획만 확인한다.
run "grant_before_redis_reset" {
  command = apply
  variables {
    node_data_access = { central = ["redis", "kafka"], daejeon = ["redis"] }
  }
  assert {
    condition = (
      output.redis.client_security_group_ids == { eks-node-central = "sg-00000011", eks-node-daejeon = "sg-00000012" } &&
      output.kafka.client_security_group_ids == { eks-node-central = "sg-00000011" }
    )
    error_message = "초기화 전 중앙·대전의 Redis 접근과 중앙의 Kafka 접근을 확인하세요."
  }
}

run "revoke_redis_before_reset" {
  command = apply
  variables {
    node_data_access = { central = ["kafka"], daejeon = [] }
  }
  assert {
    condition = (
      output.eks.node_security_group_ids == run.grant_before_redis_reset.eks.node_security_group_ids &&
      output.redis.arn == run.grant_before_redis_reset.redis.arn && length(output.redis.client_security_group_ids) == 0 &&
      output.kafka.client_security_group_ids == run.grant_before_redis_reset.kafka.client_security_group_ids &&
      output.rds.client_security_group_ids == { billing = "sg-00000005" }
    )
    error_message = "Redis를 유지한 채 모든 Redis 노드 규칙만 제거하고 노드 SG와 다른 접근은 보존하세요."
  }
}

run "plan_redis_deletion_after_revocation" {
  command = plan
  variables {
    node_data_access = { central = ["kafka"], daejeon = [] }
    redis            = null
  }
  assert {
    condition = (
      output.redis == null && output.eks.node_security_group_ids == run.revoke_redis_before_reset.eks.node_security_group_ids &&
      output.kafka.client_security_group_ids == run.revoke_redis_before_reset.kafka.client_security_group_ids &&
      output.rds.client_security_group_ids == run.revoke_redis_before_reset.rds.client_security_group_ids
    )
    error_message = "Redis만 삭제할 때 노드 SG와 Kafka·RDS 접근을 변경하지 마세요."
  }
}

run "grant_before_kafka_disposal" {
  command = apply
  variables {
    node_data_access = { central = ["redis", "kafka"], daejeon = ["kafka"] }
  }
  assert {
    condition = (
      output.kafka.client_security_group_ids == { eks-node-central = "sg-00000011", eks-node-daejeon = "sg-00000012" } &&
      output.redis.client_security_group_ids == { eks-node-central = "sg-00000011" }
    )
    error_message = "폐기 전 중앙·대전의 Kafka 접근과 중앙의 Redis 접근을 확인하세요."
  }
}

run "revoke_kafka_before_disposal" {
  command = apply
  variables {
    node_data_access = { central = ["redis"], daejeon = [] }
  }
  assert {
    condition = (
      output.eks.node_security_group_ids == run.grant_before_kafka_disposal.eks.node_security_group_ids &&
      output.kafka.instance_id == run.grant_before_kafka_disposal.kafka.instance_id &&
      output.kafka.volume_id == run.grant_before_kafka_disposal.kafka.volume_id && length(output.kafka.client_security_group_ids) == 0 &&
      output.redis.client_security_group_ids == run.grant_before_kafka_disposal.redis.client_security_group_ids &&
      output.rds.client_security_group_ids == { billing = "sg-00000005" }
    )
    error_message = "브로커와 루트를 유지한 채 모든 Kafka 노드 규칙만 제거하고 노드 SG와 다른 접근은 보존하세요."
  }
}

run "plan_kafka_deletion_after_revocation" {
  command = plan
  variables {
    node_data_access = { central = ["redis"], daejeon = [] }
    kafka            = null
  }
  assert {
    condition = (
      output.kafka == null && output.eks.node_security_group_ids == run.revoke_kafka_before_disposal.eks.node_security_group_ids &&
      output.redis.client_security_group_ids == run.revoke_kafka_before_disposal.redis.client_security_group_ids &&
      output.rds.client_security_group_ids == run.revoke_kafka_before_disposal.rds.client_security_group_ids
    )
    error_message = "Kafka만 삭제할 때 노드 SG와 Redis·RDS 접근을 변경하지 마세요."
  }
}

# 하위 모듈의 입력 검증을 직접 확인하기 위해 직전 demo 모의 출력을 정책 모듈에 그대로 전달한다.
run "grant_central_rds" {
  command = apply
  variables {
    node_data_access = { central = ["rds"] }
  }
  assert {
    condition     = output.rds.client_security_group_ids == { billing = "sg-00000005", eks-node-central = "sg-00000011" }
    error_message = "기존 수동 SG와 중앙의 PostgreSQL 접근을 확인하세요."
  }
}

run "reject_copied_rds_clients_without_central" {
  command = plan
  module {
    source = "../../modules/node-access"
  }
  variables {
    eks_enabled             = true
    node_data_access        = {}
    node_security_group_ids = {}
    service_clients         = { rds = run.grant_central_rds.rds.client_security_group_ids }
  }
  expect_failures = [var.service_clients]
}
