variable "environment" {
  description = "클러스터와 노드 이름에 사용할 실행 환경"
  type        = string
  nullable    = false

  validation {
    condition     = contains(["sandbox", "demo"], var.environment)
    error_message = "sandbox 또는 demo만 사용할 수 있습니다."
  }
}

variable "aws_account_id" {
  description = "운영 역할과 EKS 실행 역할의 소유 계정"
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^[0-9]{12}$", var.aws_account_id))
    error_message = "승인된 계정의 12자리 ID가 필요합니다."
  }
}

variable "vpc_id" {
  description = "network 모듈의 VPC ID"
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^vpc-([0-9a-f]{8}|[0-9a-f]{17})$", var.vpc_id))
    error_message = "올바른 VPC ID를 입력하세요."
  }
}

variable "vpc_cidr" {
  description = "명시한 Service CIDR과 비교할 VPC의 IPv4 네트워크 주소"
  type        = string
  default     = null

  validation {
    condition     = var.vpc_cidr == null ? true : try(can(cidrnetmask(var.vpc_cidr)) && cidrsubnet(var.vpc_cidr, 0, 0) == var.vpc_cidr, false)
    error_message = "VPC CIDR은 정렬된 IPv4 네트워크 주소여야 합니다."
  }
}

variable "service_ipv4_cidr" {
  description = "최초 생성 시 지정할 Kubernetes Service IPv4 CIDR. 생략하면 EKS가 선택합니다."
  type        = string
  default     = null

  validation {
    condition = var.service_ipv4_cidr == null ? true : try(
      can(cidrnetmask(var.service_ipv4_cidr)) &&
      cidrsubnet(var.service_ipv4_cidr, 0, 0) == var.service_ipv4_cidr &&
      can(regex("/(1[2-9]|2[0-4])$", var.service_ipv4_cidr)) &&
      (
        can(regex("^(10[.]|172[.](1[6-9]|2[0-9]|3[01])[.])", var.service_ipv4_cidr)) ||
        (startswith(var.service_ipv4_cidr, "192.168.") && tonumber(split("/", var.service_ipv4_cidr)[1]) >= 16)
      ),
      false
    )
    error_message = "Service CIDR 전체가 RFC 1918 사설 IPv4 대역에 속하도록 정렬된 /12~24 네트워크 주소를 지정하세요."
  }
}

variable "workload_subnet_ids" {
  description = "두 AZ의 프라이빗 워크로드 서브넷 ID"
  type        = tuple([string, string])
  nullable    = false

  validation {
    condition = (
      length(distinct(var.workload_subnet_ids)) == 2 &&
      alltrue([for id in var.workload_subnet_ids : can(regex("^subnet-([0-9a-f]{8}|[0-9a-f]{17})$", id))])
    )
    error_message = "서로 다른 워크로드 서브넷 두 개를 입력하세요."
  }
}

variable "data_subnet_ids" {
  description = "EKS 배치 대상에서 제외할 데이터 서브넷 두 개"
  type        = tuple([string, string])
  nullable    = false

  validation {
    condition = (
      alltrue([for id in var.data_subnet_ids : can(regex("^subnet-([0-9a-f]{8}|[0-9a-f]{17})$", id))]) &&
      length(distinct(var.data_subnet_ids)) == 2 &&
      length(setintersection(var.workload_subnet_ids, var.data_subnet_ids)) == 0
    )
    error_message = "데이터 서브넷은 서로 다르고 워크로드 서브넷과 겹치지 않아야 합니다."
  }
}

variable "role_arns" {
  description = "iam 모듈에서 정책 연결을 마친 클러스터, 워커 및 CNI 역할"
  type = object({
    cluster = string
    node    = string
    cni     = string
  })
  nullable = false

  validation {
    condition = try(
      alltrue([for arn in values(var.role_arns) : can(regex(local.role_pattern, arn))]) &&
      length(distinct([for arn in values(var.role_arns) : lower(basename(arn))])) == 3,
      false
    )
    error_message = "대상 계정의 서로 다른 실행 역할 세 개를 입력하세요."
  }
}

variable "admin_role_arn" {
  description = "초기 설치·복구에 사용할 승인된 전용 IAM 역할 ARN"
  type        = string
  nullable    = false

  validation {
    condition = (
      can(regex(local.role_pattern, var.admin_role_arn)) &&
      !strcontains(var.admin_role_arn, ":role/aws-service-role/") &&
      length(var.admin_role_arn) <= 512
    )
    error_message = "대상 계정의 별도 관리자 역할이 필요합니다. AWS 서비스 연결 역할은 사용할 수 없습니다."
  }
}

variable "operator_security_group_id" {
  description = "사설 API로 연결할 승인된 관리 호스트의 기존 전용 보안 그룹 ID"
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^sg-([0-9a-f]{8}|[0-9a-f]{17})$", var.operator_security_group_id))
    error_message = "관리 호스트의 보안 그룹 ID가 필요합니다."
  }
}

variable "kubernetes_version" {
  description = "2027년 1월 표준 지원 대상 EKS 마이너 버전"
  type        = string
  default     = "1.36"
  nullable    = false

  validation {
    condition     = contains(["1.35", "1.36", "1.37"], var.kubernetes_version)
    error_message = "시험 기간의 표준 지원 버전과 애드온 호환성을 확인하세요."
  }
}

variable "addon_versions" {
  description = "호환성을 확인한 관리형 애드온별 버전. 신규 생성 시 생략 가능하며 업그레이드 시 kube-proxy 빌드를 명시합니다."
  type        = map(string)
  default     = {}
  nullable    = false

  validation {
    condition = alltrue([for name, version in var.addon_versions :
      contains(["eks-pod-identity-agent", "vpc-cni", "kube-proxy", "coredns"], name) &&
      can(regex("^v[0-9]+[.][0-9]+[.][0-9]+-eksbuild[.][1-9][0-9]*$", version)) &&
      (name != "kube-proxy" || try(startswith(version, "v${var.kubernetes_version}."), false))
    ])
    error_message = "지원 대상 애드온과 vX.Y.Z-eksbuild.N 형식을 사용하세요. kube-proxy 마이너 버전은 클러스터와 맞추세요."
  }
}

variable "enable_alb_targets" {
  description = "demo의 중앙 워커에만 ALB 대상 식별용 SG를 연결합니다."
  type        = bool
  default     = false
  nullable    = false

  validation {
    condition     = !var.enable_alb_targets || var.environment == "demo"
    error_message = "내부 ALB 대상은 demo에서만 활성화할 수 있습니다."
  }
}

variable "data_access_node_groups" {
  description = "데이터 서비스의 출발지 식별용 SG를 연결할 노드 그룹입니다."
  type        = set(string)
  default     = []
  nullable    = false

  validation {
    condition = alltrue([
      for role in var.data_access_node_groups : try(contains(["central", "seoul", "daejeon"], role), false)
    ])
    error_message = "데이터 접근 전용 SG는 central, seoul, daejeon에만 연결할 수 있습니다."
  }
}

variable "node_group_scaling" {
  description = "그룹별 시험 용량 재정의. desired_size는 처음 만들 때만 반영합니다."
  type = map(object({
    min_size     = optional(number, 1)
    desired_size = optional(number, 1)
    max_size     = optional(number, 2)
  }))
  default  = {}
  nullable = false

  validation {
    condition = alltrue([for name, size in var.node_group_scaling : try(
      contains(keys(local.instance_types), name) &&
      alltrue([for n in values(size) : contains([1, 2], n)]) &&
      size.min_size <= size.desired_size && size.desired_size <= size.max_size,
      false
    )])
    error_message = "견적에 포함된 그룹에만 1 ≤ 최소 ≤ 초기 희망 ≤ 최대 ≤ 2의 정수 용량을 입력하세요."
  }
}
