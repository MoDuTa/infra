# 아래 조합은 정책 검사용이다. 각 서비스는 빈 맵으로 활성화해 둔다.
variables {
  eks_enabled     = true
  service_clients = { rds = {}, redis = {}, kafka = {} }
}

run "no_grants_by_default" {
  command = plan
  assert {
    condition = (
      length(output.client_security_group_ids.rds) == 0 &&
      length(output.client_security_group_ids.redis) == 0 &&
      length(output.client_security_group_ids.kafka) == 0
    )
    error_message = "EKS와 데이터 서비스가 모두 활성화돼도 기본 허용 목록은 비어 있어야 합니다."
  }
}

run "central_postgres_only" {
  command = plan
  variables {
    node_data_access        = { central = ["rds"] }
    node_security_group_ids = { central = "sg-00000001" }
  }
  assert {
    condition = (
      tomap(output.client_security_group_ids.rds) == tomap({ eks-node-central = "sg-00000001" }) &&
      length(output.client_security_group_ids.redis) == 0 &&
      length(output.client_security_group_ids.kafka) == 0
    )
    error_message = "중앙 노드 SG는 PostgreSQL에만 허용해야 합니다."
  }
}

run "seoul_redis_only" {
  command = plan
  variables {
    node_data_access        = { seoul = ["redis"] }
    node_security_group_ids = { seoul = "sg-00000002" }
  }
  assert {
    condition = (
      length(output.client_security_group_ids.rds) == 0 &&
      tomap(output.client_security_group_ids.redis) == tomap({ eks-node-seoul = "sg-00000002" }) &&
      length(output.client_security_group_ids.kafka) == 0
    )
    error_message = "서울 노드 SG는 Redis에만 허용해야 합니다."
  }
}

run "daejeon_kafka_only" {
  command = plan
  variables {
    node_data_access        = { daejeon = ["kafka"] }
    node_security_group_ids = { daejeon = "sg-00000003" }
  }
  assert {
    condition = (
      length(output.client_security_group_ids.rds) == 0 &&
      length(output.client_security_group_ids.redis) == 0 &&
      tomap(output.client_security_group_ids.kafka) == tomap({ eks-node-daejeon = "sg-00000003" })
    )
    error_message = "대전 노드 SG는 Kafka에만 허용해야 합니다."
  }
}

run "merge_shared_and_per_group_grants" {
  command = plan
  variables {
    node_data_access        = { central = ["rds", "redis", "rds"], seoul = ["rds", "kafka"] }
    node_security_group_ids = { central = "sg-00000001", seoul = "sg-00000002" }
    service_clients         = { rds = { rental = "sg-00000009" }, redis = {}, kafka = {} }
  }
  assert {
    condition = (
      tomap(output.client_security_group_ids.rds) == tomap({
        rental           = "sg-00000009"
        eks-node-central = "sg-00000001"
        eks-node-seoul   = "sg-00000002"
      }) &&
      tomap(output.client_security_group_ids.redis) == tomap({ eks-node-central = "sg-00000001" }) &&
      tomap(output.client_security_group_ids.kafka) == tomap({ eks-node-seoul = "sg-00000002" })
    )
    error_message = "기존 수동 SG와 그룹별 허용 조합을 유지하고 반복 입력은 한 번만 반영하세요."
  }
}

run "revoke_services_and_keep_node_group" {
  command = plan
  variables {
    node_data_access        = { seoul = [] }
    node_security_group_ids = { seoul = "sg-00000002" }
    service_clients         = { rds = { rental = "sg-00000009" }, redis = {}, kafka = {} }
  }
  assert {
    condition = (
      tomap(output.client_security_group_ids.rds) == tomap({ rental = "sg-00000009" }) &&
      length(output.client_security_group_ids.redis) == 0 &&
      length(output.client_security_group_ids.kafka) == 0
    )
    error_message = "빈 서비스 목록으로 회수하면 노드 SG의 접근만 사라지고 수동 SG는 유지돼야 합니다."
  }
}

run "manual_clients_without_eks" {
  command = plan
  variables {
    eks_enabled     = false
    service_clients = { redis = { gateway = "sg-00000009" }, kafka = null }
  }
  assert {
    condition = (
      length(output.client_security_group_ids.rds) == 0 &&
      tomap(output.client_security_group_ids.redis) == tomap({ gateway = "sg-00000009" }) &&
      length(output.client_security_group_ids.kafka) == 0
    )
    error_message = "EKS가 없을 때도 Redis의 수동 SG를 보존하고 비활성 서비스에는 빈 맵을 반환하세요."
  }
}

run "reject_ai" {
  command = plan
  variables {
    node_data_access        = { ai = ["rds"] }
    node_security_group_ids = { ai = "sg-00000004" }
  }
  expect_failures = [var.node_data_access]
}

run "reject_platform" {
  command = plan
  variables {
    node_data_access        = { platform = ["redis"] }
    node_security_group_ids = { platform = "sg-00000005" }
  }
  expect_failures = [var.node_data_access]
}

run "reject_unknown_group" {
  command = plan
  variables {
    node_data_access        = { unknown = ["kafka"] }
    node_security_group_ids = { unknown = "sg-00000006" }
  }
  expect_failures = [var.node_data_access]
}

run "reject_unknown_service" {
  command = plan
  variables {
    node_data_access        = { central = ["rds", "s3"] }
    node_security_group_ids = { central = "sg-00000001" }
  }
  expect_failures = [var.node_data_access]
}

run "reject_request_without_eks" {
  command = plan
  variables {
    eks_enabled             = false
    node_data_access        = { central = ["rds"] }
    node_security_group_ids = { central = "sg-00000001" }
  }
  expect_failures = [var.node_data_access]
}

run "reject_disabled_service" {
  command = plan
  variables {
    service_clients         = { rds = {}, redis = null }
    node_data_access        = { seoul = ["rds", "redis"] }
    node_security_group_ids = { seoul = "sg-00000002" }
  }
  expect_failures = [var.service_clients]
}

run "reject_omitted_service" {
  command = plan
  variables {
    service_clients         = { rds = {} }
    node_data_access        = { daejeon = ["kafka"] }
    node_security_group_ids = { daejeon = "sg-00000003" }
  }
  expect_failures = [var.service_clients]
}

run "reject_null_service_set" {
  command = plan
  variables {
    node_data_access        = { central = null }
    node_security_group_ids = { central = "sg-00000001" }
  }
  expect_failures = [var.node_data_access]
}

run "reject_null_service_element" {
  command = plan
  variables {
    node_data_access        = { central = ["rds", null] }
    node_security_group_ids = { central = "sg-00000001" }
  }
  expect_failures = [var.node_data_access]
}

run "reject_missing_node_sg" {
  command = plan
  variables {
    node_data_access = { seoul = [] }
  }
  expect_failures = [var.node_security_group_ids]
}

run "reject_mismatched_group_keys" {
  command = plan
  variables {
    node_data_access        = { central = ["rds"] }
    node_security_group_ids = { seoul = "sg-00000002" }
  }
  expect_failures = [var.node_security_group_ids]
}

run "reject_extra_node_sg" {
  command = plan
  variables {
    node_security_group_ids = { seoul = "sg-00000002" }
  }
  expect_failures = [var.node_security_group_ids]
}

run "reject_null_node_sg" {
  command = plan
  variables {
    node_data_access        = { central = ["kafka"] }
    node_security_group_ids = { central = null }
  }
  expect_failures = [var.node_security_group_ids]
}

run "reject_malformed_node_sg" {
  command = plan
  variables {
    node_data_access        = { central = ["kafka"] }
    node_security_group_ids = { central = "sg-invalid" }
  }
  expect_failures = [var.node_security_group_ids]
}

run "reject_shared_node_sg" {
  command = plan
  variables {
    node_data_access        = { central = ["rds"], seoul = ["redis"] }
    node_security_group_ids = { central = "sg-00000001", seoul = "sg-00000001" }
  }
  expect_failures = [var.node_security_group_ids]
}

run "reject_duplicate_manual_sg" {
  command = plan
  variables {
    service_clients = { rds = { billing = "sg-00000009", rental = "sg-00000009" } }
  }
  expect_failures = [var.service_clients]
}

run "reject_null_manual_sg" {
  command = plan
  variables {
    service_clients = { redis = { gateway = null } }
  }
  expect_failures = [var.service_clients]
}

run "reject_manual_sg_matching_node_sg" {
  command = plan
  variables {
    node_data_access        = { central = ["rds"] }
    node_security_group_ids = { central = "sg-00000001" }
    service_clients         = { rds = { rental = "sg-00000001" } }
  }
  expect_failures = [var.service_clients]
}

run "reject_node_sg_disguised_as_other_service_client" {
  command = plan
  variables {
    node_data_access        = { seoul = ["redis"] }
    node_security_group_ids = { seoul = "sg-00000002" }
    service_clients         = { redis = {}, kafka = { rental = "sg-00000002" } }
  }
  expect_failures = [var.service_clients]
}

run "reject_manual_grant_after_revocation" {
  command = plan
  variables {
    node_data_access        = { daejeon = [] }
    node_security_group_ids = { daejeon = "sg-00000003" }
    service_clients         = { kafka = { rental = "sg-00000003" } }
  }
  expect_failures = [var.service_clients]
}

run "reject_manual_key_collision" {
  command = plan
  variables {
    node_data_access        = { central = ["rds"] }
    node_security_group_ids = { central = "sg-00000001" }
    service_clients         = { rds = { eks-node-central = "sg-00000009" } }
  }
  expect_failures = [var.service_clients]
}

# 역할 자체를 없애면 기존 SG ID도 사라진다. 이전 출력의 자동 키는 계속 수동 입력에서 거부한다.
run "reject_rds_output_copied_after_role_removal" {
  command = plan
  variables {
    node_data_access        = {}
    node_security_group_ids = {}
    service_clients         = { rds = run.central_postgres_only.client_security_group_ids.rds }
  }
  expect_failures = [var.service_clients]
}

run "reject_reserved_redis_key_without_eks" {
  command = plan
  variables {
    eks_enabled     = false
    service_clients = { redis = { eks-node-seoul = "sg-00000009" } }
  }
  expect_failures = [var.service_clients]
}

run "reject_removed_kafka_key_while_another_role_remains" {
  command = plan
  variables {
    node_data_access        = { central = ["kafka"] }
    node_security_group_ids = { central = "sg-00000001" }
    service_clients         = { kafka = { eks-node-daejeon = "sg-00000003" } }
  }
  expect_failures = [var.service_clients]
}

run "keep_unreserved_manual_key_after_role_removal" {
  command = plan
  variables {
    service_clients = { rds = { eks-node-central-backup = "sg-00000009" } }
  }
  assert {
    condition     = tomap(output.client_security_group_ids.rds) == tomap({ eks-node-central-backup = "sg-00000009" })
    error_message = "예약 키와 접두사만 같은 정상 수동 SG는 허용해야 합니다."
  }
}

run "reject_redis_removal_before_revocation" {
  command = plan
  variables {
    node_data_access        = { central = ["redis", "kafka"] }
    node_security_group_ids = { central = "sg-00000011" }
    service_clients         = { redis = null, kafka = {} }
  }
  expect_failures = [var.service_clients]
}

run "reject_kafka_removal_before_revocation" {
  command = plan
  variables {
    node_data_access        = { central = ["redis", "kafka"] }
    node_security_group_ids = { central = "sg-00000011" }
    service_clients         = { redis = {}, kafka = null }
  }
  expect_failures = [var.service_clients]
}
