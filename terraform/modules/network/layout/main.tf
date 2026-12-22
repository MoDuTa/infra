terraform {
  required_version = ">= 1.10.0, < 2.0.0"
}

variable "vpc_cidr" {
  description = "환경에서 사용할 RFC 1918 사설 IPv4 네트워크 주소(/16~20)"
  type        = string
  nullable    = false

  validation {
    condition = try(
      can(cidrnetmask(var.vpc_cidr)) &&
      can(regex("^(10\\.|172\\.(1[6-9]|2[0-9]|3[01])\\.|192\\.168\\.)", var.vpc_cidr)) &&
      can(regex("/(1[6-9]|20)$", var.vpc_cidr)) &&
      cidrsubnet(var.vpc_cidr, 0, 0) == var.vpc_cidr,
      false
    )
    error_message = "네트워크 주소로 정렬된 RFC 1918 IPv4 CIDR(/16~20)을 입력하세요."
  }
}

# 표준 AZ 이름만 검사한다. 계정에서 실제로 사용할 수 있는 AZ는 승인 후 확인한다.
locals {
  az_suffix = {
    ap-southeast-2 = "[a-c]"
    ap-northeast-2 = "[a-d]"
  }
}

variable "aws_region" {
  description = "서브넷을 배치할 AWS 리전"
  type        = string
  nullable    = false

  validation {
    condition     = contains(keys(local.az_suffix), var.aws_region)
    error_message = "시드니 또는 서울 리전만 지원합니다."
  }
}

variable "availability_zones" {
  description = "지정 리전의 서로 다른 표준 AZ 두 개. 입력 순서로 서브넷과 demo의 AZ별 NAT를 연결합니다."
  type        = tuple([string, string])
  nullable    = false

  validation {
    condition = (
      var.availability_zones[0] != var.availability_zones[1] &&
      alltrue([for az in var.availability_zones : can(regex("^${var.aws_region}${local.az_suffix[var.aws_region]}$", az))])
    )
    error_message = "${var.aws_region} 리전의 서로 다른 표준 가용 영역 두 개를 지정하세요."
  }
}

# 앞쪽 절반은 EKS와 내부 ALB에 할당하고 뒤쪽 절반에 데이터와 NAT 대역을 분리한다.
# AZ 순서 변경 시 서브넷이 교체될 수 있으므로 최초 승인 순서를 유지한다.
locals {
  subnets = {
    for i, az in var.availability_zones : tostring(i) => {
      az       = az
      workload = try(cidrsubnet(var.vpc_cidr, 2, i), null)
      data     = try(cidrsubnet(var.vpc_cidr, 8, 128 + i), null)
      public   = try(cidrsubnet(var.vpc_cidr, 8, 192 + i), null)
    }
  }
}

output "subnets" {
  description = "순서가 고정된 AZ별 워크로드, 데이터, 퍼블릭 서브넷 CIDR"
  value       = local.subnets
}
