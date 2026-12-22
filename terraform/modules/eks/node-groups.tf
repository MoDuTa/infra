locals {
  # 새 지자체의 용량을 승인받은 뒤 이 표에 한 행을 추가한다.
  instance_types = {
    central  = "t3.large"
    seoul    = "t3.large"
    daejeon  = "t3.large"
    ai       = "t3.medium"
    platform = "t3.large"
  }
  node_tags = { for name in keys(local.instance_types) : name => {
    Name        = "${local.cluster_name}-${name}"
    NodeRole    = name
    Environment = var.environment
    Project     = "MoDuTa"
    ManagedBy   = "Terraform"
  } }
}

# 목적지 SG가 이 그룹을 출발지로 참조한다. 워커 자체에는 허용 규칙을 추가하지 않는다.
resource "aws_security_group" "node_data" {
  for_each = var.data_access_node_groups

  name        = "${local.cluster_name}-${each.key}-data"
  description = "Data client identity for ${each.key} workers"
  vpc_id      = var.vpc_id
  ingress     = []
  egress      = []
  tags        = { Name = "${local.cluster_name}-${each.key}-data", NodeRole = each.key }
}

# 수신 규칙은 alb-controller 모듈에서 전용 ALB SG를 참조해 관리한다.
resource "aws_security_group" "alb_target" {
  count = var.enable_alb_targets ? 1 : 0

  name        = "${local.cluster_name}-central-alb-target"
  description = "Internal ALB targets on central workers"
  vpc_id      = var.vpc_id
  tags        = { Name = "${local.cluster_name}-central-alb-target", NodeRole = "central" }
}

resource "aws_launch_template" "this" {
  for_each      = local.instance_types
  name          = local.node_tags[each.key].Name
  instance_type = each.value
  tags          = local.node_tags[each.key]

  network_interfaces {
    device_index                = 0
    associate_public_ip_address = false
    security_groups = concat(
      [aws_eks_cluster.this.vpc_config[0].cluster_security_group_id],
      [for role, sg in aws_security_group.node_data : sg.id if role == each.key],
      each.key == "central" ? aws_security_group.alb_target[*].id : []
    )
  }

  block_device_mappings {
    device_name = "/dev/xvda"
    ebs {
      volume_type           = "gp3"
      volume_size           = 30
      encrypted             = true
      delete_on_termination = true
    }
  }

  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }

  # AWS Provider 6.25.0은 템플릿에 인스턴스 유형이 있어야 크레딧 옵션을 전달한다.
  credit_specification {
    cpu_credits = "standard"
  }

  dynamic "tag_specifications" {
    for_each = toset(["instance", "volume"])
    content {
      resource_type = tag_specifications.value
      tags          = local.node_tags[each.key]
    }
  }
}

resource "aws_eks_node_group" "this" {
  for_each        = local.instance_types
  cluster_name    = aws_eks_cluster.this.name
  node_group_name = each.key
  node_role_arn   = var.role_arns.node
  subnet_ids      = var.workload_subnet_ids
  version         = aws_eks_cluster.this.version
  ami_type        = "AL2023_x86_64_STANDARD"
  capacity_type   = "ON_DEMAND"
  labels          = { "moduta.io/role" = each.key }
  tags            = local.node_tags[each.key]

  launch_template {
    name    = aws_launch_template.this[each.key].name
    version = aws_launch_template.this[each.key].latest_version
  }

  scaling_config {
    min_size     = try(var.node_group_scaling[each.key].min_size, 1)
    desired_size = try(var.node_group_scaling[each.key].desired_size, 1)
    max_size     = try(var.node_group_scaling[each.key].max_size, 2)
  }

  lifecycle {
    # 생성 후 희망 수량은 Autoscaler가 관리한다. 최소·최대 변경 전 실제 희망 수량을 새 범위에 맞춘다.
    ignore_changes = [scaling_config[0].desired_size]
  }

  depends_on = [
    aws_eks_access_policy_association.operator,
    aws_eks_addon.cni,
    aws_eks_addon.proxy,
  ]
}

# EKS가 ASG에 자동 설정하는 두 검색 태그는 그대로 두고, 빈 그룹의 스케줄링용 라벨을 추가한다.
resource "aws_autoscaling_group_tag" "role" {
  for_each               = aws_eks_node_group.this
  autoscaling_group_name = one(one(each.value.resources).autoscaling_groups).name

  tag {
    key                 = "k8s.io/cluster-autoscaler/node-template/label/moduta.io/role"
    value               = each.value.labels["moduta.io/role"]
    propagate_at_launch = true
  }
}
