variable "environment" {
  description = "네트워크와 같은 실행 환경"
  type        = string
  nullable    = false

  validation {
    condition     = contains(["demo", "sandbox"], var.environment)
    error_message = "sandbox 또는 demo만 지원합니다."
  }
}

variable "vpc_id" {
  description = "전용 보안 그룹을 생성할 환경 VPC ID"
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^vpc-([0-9a-f]{8}|[0-9a-f]{17})$", var.vpc_id))
    error_message = "네트워크 모듈의 VPC ID를 사용하세요."
  }
}

variable "data_subnet_ids" {
  description = "네트워크 모듈이 두 AZ에 배치한 데이터 전용 서브넷 ID"
  type        = tuple([string, string])
  nullable    = false

  validation {
    condition = (
      var.data_subnet_ids[0] != var.data_subnet_ids[1] &&
      alltrue([for id in var.data_subnet_ids : can(regex("^subnet-([0-9a-f]{8}|[0-9a-f]{17})$", id))])
    )
    error_message = "서로 다른 데이터 서브넷 ID 두 개를 입력하세요."
  }
}

variable "eks_cluster_security_group_id" {
  description = "허용 목록에서 제외할 환경 EKS 공용 보안 그룹 ID. EKS가 없으면 null입니다."
  type        = string
  default     = null
}

variable "client_security_group_ids" {
  description = "승인된 애플리케이션의 논리 이름과 전용 SG ID. 비어 있으면 수신 규칙을 만들지 않습니다."
  type        = map(string)
  default     = {}
  nullable    = false

  validation {
    condition = (
      length(distinct(values(var.client_security_group_ids))) == length(var.client_security_group_ids) &&
      alltrue([for name, id in var.client_security_group_ids :
        can(regex("^[a-z0-9]+(-[a-z0-9]+)*$", name)) && can(regex("^sg-([0-9a-f]{8}|[0-9a-f]{17})$", id))
      ])
    )
    error_message = "소문자·숫자·하이픈으로 된 서비스 이름에 중복 없는 SG ID를 연결하세요."
  }
}

variable "engine_version" {
  description = "백엔드 클라이언트와 호환성을 검토한 Redis OSS 버전"
  type        = string
  nullable    = false

  validation {
    condition     = contains(["7.0", "7.1"], var.engine_version)
    error_message = "Redis OSS 7.0 또는 7.1을 지정하세요."
  }
}

variable "node_type" {
  description = "demo 신청 사양 또는 sandbox 모의 시험용 노드 유형"
  type        = string
  nullable    = false

  validation {
    condition = var.environment == "demo" ? var.node_type == "cache.t4g.micro" : contains(
      ["cache.t3.micro", "cache.t4g.micro"], var.node_type
    )
    error_message = "demo는 cache.t4g.micro, sandbox 모의 시험은 cache.t3.micro 또는 cache.t4g.micro를 지정하세요."
  }
}

variable "user_group_id" {
  description = "기본 전권 사용자를 교체하고 ACL을 검토한 기존 Redis OSS 사용자 그룹 ID"
  type        = string
  nullable    = false

  validation {
    condition     = length(var.user_group_id) <= 40 && can(regex("^[a-z][a-z0-9]*(-[a-z0-9]+)*$", var.user_group_id))
    error_message = "승인된 사용자 그룹의 ID를 소문자로 입력하세요. 영문자로 시작하고 단어 사이 하이픈을 포함해 최대 40자입니다."
  }
}
