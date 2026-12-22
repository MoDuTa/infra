variable "environment" {
  description = "리소스 이름에 사용할 실행 환경"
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

variable "vpc_cidr" {
  description = "환경별로 승인된 사설 IPv4 CIDR. layout에서 범위를 검증합니다."
  type        = string
  nullable    = false
}

variable "availability_zones" {
  description = "할당 순서를 고정할 해당 리전의 표준 가용 영역 두 개"
  type        = tuple([string, string])
  nullable    = false
}

variable "enable_nat" {
  description = "demo에서만 AZ별 NAT Gateway·EIP와 공유 S3 Gateway Endpoint를 구성합니다."
  type        = bool
  nullable    = false

  validation {
    condition     = var.enable_nat == (var.environment == "demo")
    error_message = "sandbox는 enable_nat = false, demo는 enable_nat = true만 지원합니다."
  }
}
