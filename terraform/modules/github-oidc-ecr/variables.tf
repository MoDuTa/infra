variable "aws_account_id" {
  description = "서울 demo 환경의 승인된 AWS 계정 ID"
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^[0-9]{12}$", var.aws_account_id))
    error_message = "대상 AWS 계정 ID는 숫자 12자리여야 합니다."
  }
}

variable "create_provider" {
  description = "계정에 GitHub OIDC 공급자가 없음을 확인한 경우에만 true"
  type        = bool
  nullable    = false
}

variable "existing_provider_arn" {
  description = "재사용을 승인받은 같은 계정의 GitHub OIDC 공급자 ARN"
  type        = string
  default     = null

  validation {
    condition = var.create_provider ? var.existing_provider_arn == null : (
      var.existing_provider_arn == "arn:aws:iam::${var.aws_account_id}:oidc-provider/${local.issuer}"
    )
    error_message = "신규 생성과 재사용 중 하나만 지정하세요. 재사용 시 같은 계정의 GitHub OIDC 공급자 ARN이 필요합니다."
  }
}

variable "repository_arns" {
  description = "demo ECR 모듈이 반환한 서비스 키별 저장소 ARN"
  type        = map(string)
  nullable    = false

  validation {
    condition = alltrue([for service, arn in var.repository_arns :
      can(regex("^[a-z0-9]+(-[a-z0-9]+)*$", service)) &&
      length("moduta/demo/${service}") <= 256 &&
      arn == "arn:aws:ecr:ap-northeast-2:${var.aws_account_id}:repository/moduta/demo/${service}"
    ])
    error_message = "같은 계정의 서울 demo ECR 저장소 ARN과 서비스 키가 정확히 일치해야 합니다."
  }
}

variable "services_by_repository" {
  description = "승인한 GitHub 저장소 전체 이름과 해당 저장소에서 발행할 ECR 서비스 키 목록"
  type        = map(list(string))
  nullable    = false

  validation {
    condition = length(var.services_by_repository) > 0 && alltrue([
      for repo in keys(var.services_by_repository) : contains(keys(local.repository_ids), repo)
    ])
    error_message = "MoDuTa/backend, MoDuTa/admin-web, MoDuTa/ai-backend 중 하나 이상을 정확한 이름으로 지정하세요."
  }

  validation {
    condition = alltrue([for services in values(var.services_by_repository) : try(
      length(services) > 0 && alltrue([for service in services :
        service != null && contains(keys(var.repository_arns), service)
      ]), false
    )])
    error_message = "저장소마다 demo ECR에 존재하는 서비스 키를 하나 이상 지정하세요."
  }

  validation {
    condition = (
      length(flatten(values(var.services_by_repository))) ==
      length(distinct(flatten(values(var.services_by_repository))))
    )
    error_message = "한 서비스 키는 하나의 GitHub 저장소에 한 번만 배정할 수 있습니다."
  }
}

variable "reserved_role_arns" {
  description = "같은 환경의 기존 EKS 관리자, 제어 영역, 워커, CNI, Controller 역할과 이름 충돌을 검사합니다."
  type        = list(string)
  default     = []
  nullable    = false

  validation {
    condition = alltrue([for arn in var.reserved_role_arns :
      !contains(values(local.role_names), lower(basename(arn)))
    ])
    error_message = "이미지 발행 역할은 경로와 대소문자에 관계없이 기존 EKS 및 Controller 역할과 구분해야 합니다."
  }
}
