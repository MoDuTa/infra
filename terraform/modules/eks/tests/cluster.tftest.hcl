mock_provider "aws" {}

variables {
  environment                = "demo"
  aws_account_id             = "000000000000"
  vpc_id                     = "vpc-00000001"
  workload_subnet_ids        = ["subnet-00000001", "subnet-00000002"]
  data_subnet_ids            = ["subnet-00000003", "subnet-00000004"]
  admin_role_arn             = "arn:aws:iam::000000000000:role/ops/installer"
  operator_security_group_id = "sg-00000001"
  role_arns = {
    cluster = "arn:aws:iam::000000000000:role/cluster"
    node    = "arn:aws:iam::000000000000:role/node"
    cni     = "arn:aws:iam::000000000000:role/cni"
  }
}

run "private_control_plane" {
  command = plan

  assert {
    condition = (
      output.cluster_name == "moduta-demo" && aws_eks_cluster.this.version == "1.36" &&
      aws_eks_cluster.this.upgrade_policy[0].support_type == "STANDARD" &&
      aws_eks_cluster.this.role_arn == var.role_arns.cluster &&
      aws_eks_cluster.this.vpc_config[0].subnet_ids == toset(var.workload_subnet_ids) &&
      aws_eks_cluster.this.vpc_config[0].endpoint_private_access &&
      !aws_eks_cluster.this.vpc_config[0].endpoint_public_access
    )
    error_message = "표준 지원 클러스터는 워크로드 두 서브넷과 사설 API만 사용해야 합니다."
  }

  assert {
    condition = (
      aws_eks_cluster.this.access_config[0].authentication_mode == "API" &&
      !aws_eks_cluster.this.access_config[0].bootstrap_cluster_creator_admin_permissions &&
      aws_eks_access_entry.operator.cluster_name == output.cluster_name &&
      aws_eks_access_entry.operator.type == "STANDARD" &&
      aws_eks_access_entry.operator.principal_arn == var.admin_role_arn &&
      aws_eks_access_policy_association.operator.cluster_name == output.cluster_name &&
      one(aws_eks_access_policy_association.operator.access_scope).type == "cluster" &&
      aws_eks_access_policy_association.operator.principal_arn == var.admin_role_arn &&
      aws_eks_access_policy_association.operator.policy_arn == "arn:aws:eks::aws:cluster-access-policy/AmazonEKSClusterAdminPolicy" &&
      aws_security_group.api.vpc_id == var.vpc_id &&
      aws_vpc_security_group_ingress_rule.operator.referenced_security_group_id == var.operator_security_group_id &&
      aws_vpc_security_group_ingress_rule.operator.ip_protocol == "tcp" &&
      aws_vpc_security_group_ingress_rule.operator.from_port == 443 &&
      aws_vpc_security_group_ingress_rule.operator.to_port == 443
    )
    error_message = "관리자 신원과 사설 접속 경로를 승인된 역할과 관리 호스트로 한정하세요."
  }

  assert {
    condition = (
      !aws_eks_cluster.this.bootstrap_self_managed_addons &&
      toset(keys(output.addon_versions)) == toset(["eks-pod-identity-agent", "vpc-cni", "kube-proxy", "coredns"]) &&
      one(aws_eks_addon.cni.pod_identity_association).service_account == "aws-node" &&
      one(aws_eks_addon.cni.pod_identity_association).role_arn == var.role_arns.cni
    )
    error_message = "기본 설치를 끄고 전용 CNI 역할을 사용하는 관리형 애드온 네 개가 필요합니다."
  }
}

run "five_private_node_groups" {
  command = plan

  assert {
    condition     = length(aws_security_group.node_data) == 0 && length(output.node_security_group_ids) == 0
    error_message = "명시적으로 선택한 그룹이 없으면 워커용 데이터 SG를 만들지 마세요."
  }

  assert {
    condition = { for name, group in output.node_groups : name => group.instance_type } == {
      central  = "t3.large"
      seoul    = "t3.large"
      daejeon  = "t3.large"
      ai       = "t3.medium"
      platform = "t3.large"
    }
    error_message = "Kafka를 제외한 다섯 노드 그룹의 인스턴스 유형이 신청과 달라졌습니다."
  }

  assert {
    condition = alltrue([for name, group in aws_eks_node_group.this : (
      group.cluster_name == output.cluster_name && group.node_role_arn == var.role_arns.node &&
      group.launch_template[0].name == aws_launch_template.this[name].name &&
      group.subnet_ids == toset(var.workload_subnet_ids) && group.capacity_type == "ON_DEMAND" &&
      group.scaling_config[0].min_size == 1 && group.scaling_config[0].desired_size == 1 &&
      group.scaling_config[0].max_size == 2 && length(group.remote_access) == 0 &&
      group.labels["moduta.io/role"] == name && group.tags["NodeRole"] == name &&
      group.tags["Environment"] == var.environment &&
      one(aws_autoscaling_group_tag.role[name].tag).value == name
    )])
    error_message = "그룹별 워커 수, 사설망, 역할, 태그 또는 노드 선택 라벨을 확인하세요."
  }

  assert {
    condition = length(aws_launch_template.this) == 5 && alltrue([for name, lt in aws_launch_template.this : (
      lt.key_name == null && !tobool(lt.network_interfaces[0].associate_public_ip_address) &&
      lt.metadata_options[0].http_tokens == "required" && lt.metadata_options[0].http_put_response_hop_limit == 1 &&
      lt.credit_specification[0].cpu_credits == "standard" &&
      lt.block_device_mappings[0].device_name == "/dev/xvda" &&
      lt.block_device_mappings[0].ebs[0].volume_size == 30 &&
      lt.block_device_mappings[0].ebs[0].volume_type == "gp3" &&
      tobool(lt.block_device_mappings[0].ebs[0].encrypted) &&
      tobool(lt.block_device_mappings[0].ebs[0].delete_on_termination) &&
      length(lt.tag_specifications) == 2 &&
      alltrue([for spec in lt.tag_specifications : spec.tags["NodeRole"] == name && spec.tags["Environment"] == "demo"])
    )])
    error_message = "워커는 SSH 키와 공인 IP 없이 IMDSv2와 암호화된 gp3 30GiB를 사용해야 합니다."
  }
}

run "custom_capacity_and_versions" {
  command = plan
  variables {
    environment        = "sandbox"
    kubernetes_version = "1.35"
    addon_versions     = { kube-proxy = "v1.35.3-eksbuild.13", vpc-cni = "v1.22.3-eksbuild.1" }
    node_group_scaling = { central = { desired_size = 2 } }
  }
  assert {
    condition = (
      output.cluster_name == "moduta-sandbox" &&
      aws_eks_cluster.this.vpc_config[0].endpoint_private_access &&
      !aws_eks_cluster.this.vpc_config[0].endpoint_public_access &&
      toset(keys(output.node_groups)) == toset(["central", "seoul", "daejeon", "ai", "platform"]) &&
      output.node_groups["central"].desired_size == 2 && output.node_groups["seoul"].desired_size == 1 &&
      aws_eks_cluster.this.version == "1.35" && aws_eks_addon.proxy.addon_version == var.addon_versions["kube-proxy"] &&
      aws_eks_addon.cni.addon_version == var.addon_versions["vpc-cni"]
    )
    error_message = "환경 이름, 그룹별 수량 또는 애드온 버전이 입력과 다릅니다."
  }
}

run "reject_over_budget" {
  command = plan
  variables {
    node_group_scaling = { seoul = { max_size = 3 } }
  }
  expect_failures = [var.node_group_scaling]
}

run "reject_fractional_workers" {
  command = plan
  variables {
    node_group_scaling = { ai = { desired_size = 1.5 } }
  }
  expect_failures = [var.node_group_scaling]
}

run "reject_inverted_range" {
  command = plan
  variables {
    node_group_scaling = { central = { min_size = 2, desired_size = 1 } }
  }
  expect_failures = [var.node_group_scaling]
}

run "reject_kafka_group" {
  command = plan
  variables {
    node_group_scaling = { kafka = {} }
  }
  expect_failures = [var.node_group_scaling]
}

run "reject_duplicate_workload_subnets" {
  command = plan
  variables {
    workload_subnet_ids = ["subnet-00000001", "subnet-00000001"]
  }
  expect_failures = [var.workload_subnet_ids]
}

run "reject_data_overlap" {
  command = plan
  variables {
    data_subnet_ids = ["subnet-00000002", "subnet-00000004"]
  }
  expect_failures = [var.data_subnet_ids]
}

run "reject_worker_as_admin" {
  command = plan
  variables {
    admin_role_arn = "arn:aws:iam::000000000000:role/node"
  }
  expect_failures = [aws_eks_cluster.this]
}

run "reject_service_linked_admin" {
  command = plan
  variables {
    admin_role_arn = "arn:aws:iam::000000000000:role/aws-service-role/eks.amazonaws.com/AWSServiceRoleForAmazonEKS"
  }
  expect_failures = [var.admin_role_arn]
}

run "reject_non_role_admin" {
  command = plan
  variables {
    admin_role_arn = "arn:aws:iam::000000000000:root"
  }
  expect_failures = [var.admin_role_arn]
}

run "reject_extended_support" {
  command = plan
  variables {
    kubernetes_version = "1.34"
  }
  expect_failures = [var.kubernetes_version]
}

run "reject_wrong_proxy_minor" {
  command = plan
  variables {
    addon_versions = { kube-proxy = "v1.34.1-eksbuild.1" }
  }
  expect_failures = [var.addon_versions]
}

run "reject_cni_without_pod_identity" {
  command = plan
  variables {
    addon_versions = { vpc-cni = "v1.15.4-eksbuild.1" }
  }
  expect_failures = [aws_eks_cluster.this]
}

run "rotate_operator" {
  command = plan
  variables {
    admin_role_arn = "arn:aws:iam::000000000000:role/ops/replacement"
  }
  assert {
    condition = (
      aws_eks_access_entry.operator.principal_arn == var.admin_role_arn &&
      aws_eks_access_policy_association.operator.principal_arn == aws_eks_access_entry.operator.principal_arn &&
      !aws_eks_cluster.this.access_config[0].bootstrap_cluster_creator_admin_permissions
    )
    error_message = "운영자 변경 시 지정한 역할에만 클러스터 정책을 연결하세요."
  }
}

run "default_service_cidr" {
  command = plan
  assert {
    condition     = var.service_ipv4_cidr == null && var.vpc_cidr == null
    error_message = "기존 호출에서는 Service CIDR과 VPC CIDR을 생략할 수 있어야 합니다."
  }
}

run "explicit_service_cidr" {
  command = plan
  variables {
    vpc_cidr          = "10.42.0.0/16"
    service_ipv4_cidr = "172.16.0.0/12"
  }
  assert {
    condition     = one(aws_eks_cluster.this.kubernetes_network_config).service_ipv4_cidr == var.service_ipv4_cidr
    error_message = "유효한 Service CIDR이 클러스터에 전달되어야 합니다."
  }
}

run "adjacent_service_cidr" {
  command = plan
  variables {
    vpc_cidr          = "10.42.0.0/16"
    service_ipv4_cidr = "10.43.0.0/16"
  }
  assert {
    condition     = one(aws_eks_cluster.this.kubernetes_network_config).service_ipv4_cidr == var.service_ipv4_cidr
    error_message = "유효한 Service CIDR이 클러스터에 전달되어야 합니다."
  }
}

run "small_service_cidr" {
  command = plan
  variables {
    vpc_cidr          = "10.42.0.0/16"
    service_ipv4_cidr = "192.168.255.0/24"
  }
  assert {
    condition     = one(aws_eks_cluster.this.kubernetes_network_config).service_ipv4_cidr == var.service_ipv4_cidr
    error_message = "유효한 Service CIDR이 클러스터에 전달되어야 합니다."
  }
}

run "reject_service_cidr_malformed" {
  command = plan
  variables {
    vpc_cidr          = "10.42.0.0/16"
    service_ipv4_cidr = "bad-cidr"
  }
  expect_failures = [var.service_ipv4_cidr]
}

run "reject_service_cidr_host_bits" {
  command = plan
  variables {
    vpc_cidr          = "10.42.0.0/16"
    service_ipv4_cidr = "10.44.0.1/16"
  }
  expect_failures = [var.service_ipv4_cidr]
}

run "reject_service_cidr_ipv6" {
  command = plan
  variables {
    vpc_cidr          = "10.42.0.0/16"
    service_ipv4_cidr = "fd00::/16"
  }
  expect_failures = [var.service_ipv4_cidr]
}

run "reject_service_cidr_public" {
  command = plan
  variables {
    vpc_cidr          = "10.42.0.0/16"
    service_ipv4_cidr = "172.32.0.0/16"
  }
  expect_failures = [var.service_ipv4_cidr]
}

run "reject_service_cidr_partially_private" {
  command = plan
  variables {
    vpc_cidr          = "10.42.0.0/16"
    service_ipv4_cidr = "192.168.0.0/15"
  }
  expect_failures = [var.service_ipv4_cidr]
}

run "reject_service_cidr_too_large" {
  command = plan
  variables {
    vpc_cidr          = "10.42.0.0/16"
    service_ipv4_cidr = "10.64.0.0/11"
  }
  expect_failures = [var.service_ipv4_cidr]
}

run "reject_service_cidr_too_small" {
  command = plan
  variables {
    vpc_cidr          = "10.42.0.0/16"
    service_ipv4_cidr = "10.44.0.0/25"
  }
  expect_failures = [var.service_ipv4_cidr]
}

run "reject_service_cidr_same_as_vpc" {
  command = plan
  variables {
    vpc_cidr          = "10.42.0.0/16"
    service_ipv4_cidr = "10.42.0.0/16"
  }
  expect_failures = [aws_eks_cluster.this]
}

run "reject_service_cidr_inside_vpc" {
  command = plan
  variables {
    vpc_cidr          = "10.42.0.0/16"
    service_ipv4_cidr = "10.42.128.0/17"
  }
  expect_failures = [aws_eks_cluster.this]
}

run "reject_service_cidr_contains_vpc" {
  command = plan
  variables {
    vpc_cidr          = "10.42.0.0/16"
    service_ipv4_cidr = "10.32.0.0/12"
  }
  expect_failures = [aws_eks_cluster.this]
}

run "reject_service_cidr_without_vpc" {
  command = plan
  variables {
    service_ipv4_cidr = "10.44.0.0/16"
  }
  expect_failures = [aws_eks_cluster.this]
}

run "reject_ai_data_sg" {
  command = plan
  variables {
    data_access_node_groups = ["ai"]
  }
  expect_failures = [var.data_access_node_groups]
}

run "reject_platform_data_sg" {
  command = plan
  variables {
    data_access_node_groups = ["platform"]
  }
  expect_failures = [var.data_access_node_groups]
}

run "reject_unknown_data_group" {
  command = plan
  variables {
    data_access_node_groups = ["central", "unknown"]
  }
  expect_failures = [var.data_access_node_groups]
}

run "reject_null_data_group" {
  command = plan
  variables {
    data_access_node_groups = [null]
  }
  expect_failures = [var.data_access_node_groups]
}

run "attach_selected_data_groups" {
  command = apply
  variables {
    data_access_node_groups = ["central", "daejeon"]
    node_group_scaling      = { central = { desired_size = 2 } }
  }

  # ASG 태그가 참조하는 EKS 반환값을 모의 상태에 제공한다.
  override_resource {
    target = aws_eks_node_group.this
    values = {
      resources = [{ autoscaling_groups = [{ name = "mock-workers" }], remote_access_security_group_id = "" }]
    }
  }
  override_resource {
    target = aws_security_group.node_data["central"]
    values = { id = "sg-00000011" }
  }
  override_resource {
    target = aws_security_group.node_data["daejeon"]
    values = { id = "sg-00000012" }
  }

  assert {
    condition = (
      output.node_security_group_ids == { central = "sg-00000011", daejeon = "sg-00000012" } &&
      alltrue([for role, sg in aws_security_group.node_data :
        sg.vpc_id == var.vpc_id && sg.tags.NodeRole == role && length(sg.ingress) == 0 && length(sg.egress) == 0
      ])
    )
    error_message = "선택한 역할마다 같은 VPC에 수신·송신 규칙이 없는 별도의 SG가 필요합니다."
  }

  assert {
    condition = alltrue([for role, lt in aws_launch_template.this :
      lt.network_interfaces[0].security_groups == toset(compact([
        output.cluster_security_group_id, lookup(output.node_security_group_ids, role, null)
      ]))
    ])
    error_message = "다섯 그룹 모두 클러스터 SG를 유지하고 선택된 역할에만 해당 전용 SG를 추가하세요."
  }

  assert {
    condition = length(aws_eks_node_group.this) == 5 && alltrue([for role, group in aws_eks_node_group.this : (
      group.ami_type == "AL2023_x86_64_STANDARD" && group.labels["moduta.io/role"] == role &&
      length(group.taint) == 0 && aws_launch_template.this[role].instance_type == (role == "ai" ? "t3.medium" : "t3.large") &&
      group.scaling_config[0].min_size == 1 && group.scaling_config[0].max_size == 2 &&
      group.scaling_config[0].desired_size == (role == "central" ? 2 : 1)
    )])
    error_message = "전용 SG 연결 시 기존 AMI, 라벨, taint, 인스턴스 유형과 그룹별 용량을 유지하세요."
  }
}

run "alb_target_disabled" {
  command = plan
  assert {
    condition     = output.alb_target_security_group_id == null && length(aws_security_group.alb_target) == 0
    error_message = "기본 구성에서 ALB 대상 SG를 생성하지 않습니다."
  }
}

run "reject_sandbox_alb_target" {
  command = plan
  variables {
    environment        = "sandbox"
    enable_alb_targets = true
  }
  expect_failures = [var.enable_alb_targets]
}

run "only_central_receives_alb_traffic" {
  command = apply
  variables {
    enable_alb_targets      = true
    data_access_node_groups = ["central"]
  }

  override_resource {
    target = aws_eks_node_group.this
    values = {
      resources = [{ autoscaling_groups = [{ name = "mock-workers" }], remote_access_security_group_id = "" }]
    }
  }
  override_resource {
    target = aws_security_group.alb_target[0]
    values = { id = "sg-00000021" }
  }
  override_resource {
    target = aws_security_group.node_data["central"]
    values = { id = "sg-00000011" }
  }

  assert {
    condition = (
      output.alb_target_security_group_id == "sg-00000021" &&
      aws_security_group.alb_target[0].vpc_id == var.vpc_id &&
      output.node_security_group_ids == { central = "sg-00000011" } &&
      alltrue([for role, lt in aws_launch_template.this :
        lt.network_interfaces[0].security_groups == toset(concat(
          [output.cluster_security_group_id], role == "central" ? ["sg-00000011", "sg-00000021"] : []
        )) && lt.metadata_options[0].http_put_response_hop_limit == 1
      ]) &&
      one(aws_eks_addon.cni.pod_identity_association).role_arn == var.role_arns.cni &&
      one(aws_eks_addon.cni.pod_identity_association).service_account == "aws-node"
    )
    error_message = "ALB 대상 SG만 중앙 워커에 추가하고 데이터 SG, 클러스터 SG, IMDS와 CNI 연결을 유지해야 합니다."
  }
}
