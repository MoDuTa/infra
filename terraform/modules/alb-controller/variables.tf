variable "aws_account_id" {
  description = "교육기관에서 승인한 demo AWS 계정 ID"
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^[0-9]{12}$", var.aws_account_id))
    error_message = "대상 계정의 12자리 ID가 필요합니다."
  }
}

variable "cluster_name" {
  description = "서울 demo 환경의 공유 EKS 클러스터 이름"
  type        = string
  nullable    = false

  validation {
    condition     = var.cluster_name == "moduta-demo"
    error_message = "ALB Controller는 moduta-demo 클러스터만 지원합니다."
  }
}

variable "create_role" {
  description = "새 전용 역할에만 직접 정책을 연결합니다."
  type        = bool
  nullable    = false
}

variable "existing_role_arn" {
  description = "이미 신뢰 관계와 정책이 준비된 Controller 전용 IAM 역할 ARN"
  type        = string
  default     = null

  validation {
    condition     = var.create_role == (var.existing_role_arn == null)
    error_message = "역할 생성 시 기존 ARN을 비우고 재사용 시 전용 역할 ARN을 제공하세요."
  }

  validation {
    condition = var.existing_role_arn == null ? true : (
      can(regex("^arn:aws:iam::${var.aws_account_id}:role/([a-zA-Z0-9+=,.@_-]+/)*[a-zA-Z0-9+=,.@_-]{1,64}$", var.existing_role_arn)) &&
      !strcontains(lower(var.existing_role_arn), ":role/aws-service-role/") &&
      length(var.existing_role_arn) <= 512
    )
    error_message = "동일 계정의 유효한 IAM 역할 ARN이 필요합니다. AWS 서비스 연결 역할은 사용할 수 없습니다."
  }
}

variable "vpc_id" {
  description = "공유 EKS가 사용하는 demo VPC ID"
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^vpc-([0-9a-f]{8}|[0-9a-f]{17})$", var.vpc_id))
    error_message = "올바른 VPC ID를 입력하세요."
  }
}

variable "workload_subnet_ids" {
  description = "network 모듈의 서로 다른 두 AZ 워크로드 서브넷 ID"
  type        = tuple([string, string])
  nullable    = false

  validation {
    condition = (
      length(distinct(var.workload_subnet_ids)) == 2 &&
      alltrue([for id in var.workload_subnet_ids : can(regex("^subnet-([0-9a-f]{8}|[0-9a-f]{17})$", id))])
    )
    error_message = "서로 다른 워크로드 서브넷 ID 두 개가 필요합니다."
  }
}

variable "target_security_group_id" {
  description = "central 워커에만 연결한 ALB 대상 전용 SG ID"
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^sg-([0-9a-f]{8}|[0-9a-f]{17})$", var.target_security_group_id))
    error_message = "ALB 대상 전용 보안 그룹 ID를 입력하세요."
  }
}
