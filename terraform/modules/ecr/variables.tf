variable "environment" {
  description = "저장소 이름을 구분하는 실행 환경"
  type        = string
  nullable    = false

  validation {
    condition     = contains(["sandbox", "demo"], var.environment)
    error_message = "sandbox 또는 demo만 사용할 수 있습니다."
  }
}

variable "services" {
  description = "환경에서 이미지 발행을 승인한 서비스 식별자 집합. 지자체별로 중복 등록하지 않습니다."
  type        = set(string)
  nullable    = false

  validation {
    condition = length(var.services) > 0 && alltrue([for service in var.services : try(
      can(regex("^[a-z0-9]+(-[a-z0-9]+)*$", service)) &&
      length("moduta/${var.environment}/${service}") <= 256,
      false
    )])
    error_message = "서비스를 하나 이상 지정하세요. 소문자·숫자와 단어 사이의 하이픈만 허용하며 전체 저장소 이름은 256자 이하입니다."
  }
}

variable "untagged_expiry_days" {
  description = "태그 없는 이미지의 푸시 시점 기준 만료 일수. null이면 수명 주기 정책을 만들지 않습니다."
  type        = number
  default     = null

  validation {
    condition = var.untagged_expiry_days == null ? true : (
      var.untagged_expiry_days >= 1 && floor(var.untagged_expiry_days) == var.untagged_expiry_days
    )
    error_message = "태그 없는 이미지 만료 일수는 양의 정수여야 합니다."
  }
}
