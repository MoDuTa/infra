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
  description = "백엔드와 협의한 PostgreSQL 메이저 버전. 파라미터 그룹 패밀리도 같은 값에서 결정합니다."
  type        = string
  nullable    = false

  validation {
    condition     = contains(["16", "17"], var.engine_version)
    error_message = "검토한 PostgreSQL 메이저 버전 16 또는 17을 지정하세요."
  }
}

variable "instance_class" {
  description = "demo 신청 사양 또는 sandbox 모의 시험용 DB 인스턴스 클래스"
  type        = string
  nullable    = false

  validation {
    condition = var.environment == "demo" ? var.instance_class == "db.t4g.medium" : contains(
      ["db.t3.micro", "db.t4g.micro", "db.t4g.small", "db.t4g.medium"], var.instance_class
    )
    error_message = "demo는 db.t4g.medium, sandbox 모의 시험은 허용된 소형 인스턴스 사양을 지정하세요."
  }
}

variable "allocated_storage" {
  description = "암호화된 gp3 스토리지 크기(GiB)"
  type        = number
  nullable    = false

  validation {
    condition = var.environment == "demo" ? var.allocated_storage == 50 : (
      var.allocated_storage >= 20 && var.allocated_storage <= 50 && floor(var.allocated_storage) == var.allocated_storage
    )
    error_message = "demo는 50GiB, sandbox는 20~50GiB의 정수 용량을 지정하세요."
  }
}

variable "backup_retention_period" {
  description = "자동 백업을 보존할 일수"
  type        = number
  default     = 7
  nullable    = false

  validation {
    condition = (
      var.backup_retention_period >= 1 && var.backup_retention_period <= 35 &&
      floor(var.backup_retention_period) == var.backup_retention_period
    )
    error_message = "자동 백업을 유지하도록 1~35 사이의 정수 일수를 지정하세요."
  }
}

variable "maintenance_window" {
  description = "주간 유지보수 구간(UTC). 예시 sun:22:00-sun:23:00. 생략하면 RDS가 선택합니다."
  type        = string
  default     = null

  validation {
    condition = var.maintenance_window == null ? true : try(
      length(split("-", var.maintenance_window)) == 2 &&
      alltrue([for part in split("-", var.maintenance_window) :
        can(regex("^(mon|tue|wed|thu|fri|sat|sun):([01][0-9]|2[0-3]):[0-5][0-9]$", part))
      ]) &&
      # 주 경계를 넘는 구간도 분 단위로 계산하고 매일 백업할 최소 30분을 남긴다.
      alltrue([for minutes in [
        (10080 + sum([for i, part in split("-", var.maintenance_window) : (i == 0 ? -1 : 1) * (
          index(["mon", "tue", "wed", "thu", "fri", "sat", "sun"], substr(part, 0, 3)) * 1440 +
          tonumber(substr(part, 4, 2)) * 60 + tonumber(substr(part, 7, 2))
        )])) % 10080
      ] : minutes >= 30 && minutes <= 1440 - 30]),
      false
    )
    error_message = "UTC 기준 요일:시:분-요일:시:분 형식으로 30분 이상 23시간 30분 이하를 지정하세요."
  }
}

variable "deletion_protection" {
  description = "RDS 삭제 보호. 승인된 폐기 준비 단계에서만 별도 변경합니다."
  type        = bool
  default     = true
  nullable    = false
}

variable "snapshot_generation" {
  description = "최종 스냅샷 이름 갱신 회차. DB 단독 교체·복원 후 다음 삭제 전에 별도 변경으로 올립니다."
  type        = number
  default     = 1
  nullable    = false

  validation {
    condition     = var.snapshot_generation >= 1 && floor(var.snapshot_generation) == var.snapshot_generation
    error_message = "스냅샷 회차는 1 이상의 정수로 지정하세요."
  }
}
