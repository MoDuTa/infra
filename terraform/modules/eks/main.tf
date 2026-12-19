locals {
  # 짧은 쪽의 프리픽스로 두 네트워크 주소를 비교하면 어느 쪽이 더 넓어도 중복을 검출한다.
  common_prefix = try(min(
    tonumber(split("/", var.vpc_cidr)[1]),
    tonumber(split("/", var.service_ipv4_cidr)[1])
  ), null)

  cluster_name = "moduta-${var.environment}"
  role_pattern = "^arn:aws:iam::${var.aws_account_id}:role/([a-zA-Z0-9+=,.@_-]+/)*[a-zA-Z0-9+=,.@_-]{1,64}$"
}

resource "aws_eks_cluster" "this" {
  name                          = local.cluster_name
  role_arn                      = var.role_arns.cluster
  version                       = var.kubernetes_version
  bootstrap_self_managed_addons = false

  upgrade_policy {
    support_type = "STANDARD"
  }

  access_config {
    authentication_mode                         = "API"
    bootstrap_cluster_creator_admin_permissions = false
  }

  dynamic "kubernetes_network_config" {
    for_each = var.service_ipv4_cidr[*]
    content {
      service_ipv4_cidr = kubernetes_network_config.value
    }
  }

  vpc_config {
    subnet_ids              = var.workload_subnet_ids
    security_group_ids      = [aws_security_group.api.id]
    endpoint_private_access = true
    endpoint_public_access  = false
  }

  lifecycle {

    precondition {
      condition = var.service_ipv4_cidr == null ? true : try(
        cidrhost("${split("/", var.service_ipv4_cidr)[0]}/${local.common_prefix}", 0) !=
        cidrhost("${split("/", var.vpc_cidr)[0]}/${local.common_prefix}", 0),
        false
      )
      error_message = "Service CIDR 지정 시 vpc_cidr도 필요하며 두 대역은 서로 겹칠 수 없습니다."
    }

    # 직접 생성한 IAM 역할의 ARN은 최초 계획 시점에는 알 수 없다.
    precondition {
      condition = !contains(
        [for arn in values(var.role_arns) : lower(basename(arn))],
        lower(basename(var.admin_role_arn))
      )
      error_message = "클러스터, 노드, CNI 역할은 관리자 역할과 겸용할 수 없습니다."
    }

    precondition {
      condition = local.cni_version == null ? true : (
        local.cni_version[0] > 1 ||
        (local.cni_version[0] == 1 && local.cni_version[1] > 15) ||
        (local.cni_version[0] == 1 && local.cni_version[1] == 15 && local.cni_version[2] >= 5)
      )
      error_message = "Pod Identity를 사용하는 VPC CNI는 v1.15.5-eksbuild.1 이상이어야 합니다."
    }
  }

  depends_on = [aws_vpc_security_group_ingress_rule.operator]
}
