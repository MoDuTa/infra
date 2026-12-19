locals {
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

  vpc_config {
    subnet_ids              = var.workload_subnet_ids
    security_group_ids      = [aws_security_group.api.id]
    endpoint_private_access = true
    endpoint_public_access  = false
  }

  lifecycle {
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
