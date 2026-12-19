variable "environment" {
  description = "역할과 EKS 클러스터 이름을 구분하는 실행 환경"
  type        = string
  nullable    = false

  validation {
    condition     = contains(["sandbox", "demo"], var.environment)
    error_message = "sandbox 또는 demo만 사용할 수 있습니다."
  }
}

variable "aws_region" {
  description = "환경 루트의 AWS 공급자와 동일한 리전"
  type        = string
  nullable    = false

  validation {
    condition = var.aws_region == lookup({
      sandbox = "ap-southeast-2"
      demo    = "ap-northeast-2"
    }, var.environment, null)
    error_message = "sandbox는 시드니, demo는 서울 리전만 사용할 수 있습니다."
  }
}

variable "aws_account_id" {
  description = "EKS Pod Identity 신뢰 조건과 기존 역할 ARN 검증에 사용할 대상 계정 ID"
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^[0-9]{12}$", var.aws_account_id))
    error_message = "대상 계정의 12자리 ID를 입력하세요."
  }
}

variable "create_roles" {
  description = "true이면 세 역할을 생성하고 false이면 제공된 역할만 사용합니다."
  type        = bool
  default     = true
  nullable    = false
}

variable "existing_role_arns" {
  description = "재사용할 클러스터, EC2 워커, VPC CNI 전용 IAM 역할 ARN"
  type = object({
    cluster = string
    node    = string
    cni     = string
  })
  default = null

  validation {
    condition     = var.create_roles == (var.existing_role_arns == null)
    error_message = "역할 생성 시 existing_role_arns를 비우고, 재사용 시 create_roles를 false로 설정하고 세 역할을 모두 입력하세요."
  }

  validation {
    condition = var.existing_role_arns == null ? true : try(
      alltrue([for arn in values(var.existing_role_arns) :
        can(regex("^arn:aws:iam::${var.aws_account_id}:role/([a-zA-Z0-9+=,.@_-]+/)*[a-zA-Z0-9+=,.@_-]{1,64}$", arn)) &&
        length(trimsuffix(trimprefix(arn, "arn:aws:iam::${var.aws_account_id}:role"), basename(arn))) <= 512
      ]) &&
      length(distinct([for arn in values(var.existing_role_arns) : lower(basename(arn))])) == 3,
      false
    )
    error_message = "대상 계정에서 이름이 서로 다른 IAM 역할 ARN 세 개를 입력하세요. 경로는 영숫자와 +=,.@_- 문자를 지원합니다."
  }
}
