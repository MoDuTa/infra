variable "aws_account_id" {
  description = "부트캠프 또는 별도 승인된 대상 계정의 12자리 ID"
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^[0-9]{12}$", var.aws_account_id))
    error_message = "승인된 대상 계정 ID 12자리를 확인하세요."
  }
}

variable "vpc_cidr" {
  description = "이 환경에 할당된 사설 IPv4 CIDR(/16~20)"
  type        = string
  nullable    = false
}

variable "availability_zones" {
  description = "계정에서 확인한 서울 리전 AZ 두 개를 고정된 순서로 입력합니다."
  type        = tuple([string, string])
  nullable    = false
}
