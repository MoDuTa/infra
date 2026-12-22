variable "aws_account_id" {
  description = "로컬 모의 검사에 사용할 가상 계정 ID 12자리"
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^[0-9]{12}$", var.aws_account_id))
    error_message = "모의 계정 ID 12자리를 확인하세요."
  }
}

variable "vpc_cidr" {
  description = "이 환경에 할당된 사설 IPv4 CIDR(/16~20)"
  type        = string
  nullable    = false
}

variable "availability_zones" {
  description = "모의 검사에 사용할 시드니 리전의 표준 AZ 두 개를 고정된 순서로 입력합니다."
  type        = tuple([string, string])
  nullable    = false

  validation {
    condition     = alltrue([for az in var.availability_zones : try(startswith(az, local.aws_region), false)])
    error_message = "${local.environment}의 AZ는 모두 ${local.aws_region} 리전에 속해야 합니다."
  }
}

variable "eks" {
  description = "모의 EKS 구성. null이면 IAM과 EKS를 모두 비활성화합니다."
  type = object({
    admin_role_arn             = string
    operator_security_group_id = string
    create_roles               = bool
    existing_role_arns = optional(object({
      cluster = string
      node    = string
      cni     = string
    }))
    service_ipv4_cidr  = optional(string)
    kubernetes_version = optional(string)
    addon_versions     = optional(map(string))
    node_group_scaling = optional(map(object({
      min_size     = optional(number, 1)
      desired_size = optional(number, 1)
      max_size     = optional(number, 2)
    })))
  })
  default = null

  validation {
    condition = var.eks == null ? true : (
      var.eks.create_roles != null &&
      var.eks.create_roles == (var.eks.existing_role_arns == null) &&
      var.eks.admin_role_arn != null && var.eks.operator_security_group_id != null
    )
    error_message = "관리자 역할과 접속 보안 그룹을 지정하고, 역할을 생성하거나 기존 ARN 세 개를 제공하세요."
  }

  validation {
    condition     = var.eks == null || var.workload_egress_verified
    error_message = "NAT가 없는 sandbox의 EKS 모의 시험은 워커 송신 경로 확인 조건(workload_egress_verified)이 필요합니다."
  }
}

variable "workload_egress_verified" {
  description = "EKS 모의 시험에서 사설 워커의 AWS 서비스 접근 경로가 검증된 조건을 나타냅니다. 실제 배포를 승인하지 않습니다."
  type        = bool
  default     = false
  nullable    = false
}

variable "ecr" {
  description = "모의 Private ECR 구성. null이면 저장소를 생성하지 않습니다."
  type = object({
    services             = set(string)
    untagged_expiry_days = optional(number)
  })
  default = null

  validation {
    condition     = var.ecr == null ? true : try(length(var.ecr.services) > 0, false)
    error_message = "ECR 활성화 시 서비스 식별자를 하나 이상 입력하세요."
  }
}

variable "model_s3" {
  description = "검증된 AI 모델 전용 S3 구성. null이면 모델 버킷을 생성하지 않습니다."
  type = object({
    bucket_suffix                          = string
    model_prefixes                         = map(string)
    abort_incomplete_multipart_upload_days = optional(number)
  })
  default = null

  validation {
    condition = var.model_s3 == null ? true : try(
      var.model_s3.bucket_suffix != null && length(var.model_s3.model_prefixes) > 0,
      false
    )
    error_message = "모델 버킷의 고유 접미사와 모델별 경로를 하나 이상 입력하세요."
  }
}

variable "node_data_access" {
  description = "승인된 central·seoul·daejeon 노드 그룹별 데이터 서비스(rds, redis, kafka). 기본값은 접근 없음입니다."
  type        = map(set(string))
  default     = {}
  nullable    = false
}

variable "rds" {
  description = "모의 PostgreSQL 구성. 기존 DB를 정지할 때 null로 변경하면 삭제가 계획됩니다."
  type = object({
    engine_version            = string
    instance_class            = optional(string)
    allocated_storage         = optional(number)
    client_security_group_ids = optional(map(string), {})
    backup_retention_period   = optional(number)
    maintenance_window        = optional(string)
    deletion_protection       = optional(bool)
    snapshot_generation       = optional(number)
  })
  default = null

  validation {
    condition = var.rds == null ? true : alltrue([
      for id in values(var.rds.client_security_group_ids) : id != local.eks_cluster_security_group_id
    ])
    error_message = "RDS 접근에 EKS 공용 보안 그룹을 사용할 수 없습니다."
  }

  validation {
    condition     = var.rds == null ? true : var.rds.instance_class != null && var.rds.allocated_storage != null
    error_message = "sandbox 모의 입력에 DB 인스턴스 클래스와 용량을 반드시 지정하세요."
  }
}

variable "redis" {
  description = "모의 사용자 그룹과 연결할 Redis OSS 구성. null로 변경하면 기존 복제 그룹 삭제가 계획됩니다."
  type = object({
    engine_version            = string
    node_type                 = optional(string)
    user_group_id             = optional(string)
    client_security_group_ids = optional(map(string), {})
  })
  default = null

  validation {
    condition = var.redis == null ? true : alltrue([
      for id in values(var.redis.client_security_group_ids) : id != local.eks_cluster_security_group_id
    ])
    error_message = "Redis 접근에 EKS 공용 보안 그룹을 사용할 수 없습니다."
  }

  validation {
    condition     = var.redis == null ? true : try(trimspace(var.redis.user_group_id) != "", false)
    error_message = "Redis 모의 시험에 기존 ElastiCache 사용자 그룹을 나타내는 ID가 필요합니다."
  }

  validation {
    condition     = var.redis == null ? true : var.redis.node_type != null
    error_message = "sandbox 모의 입력에 Redis 노드 유형을 반드시 지정하세요."
  }
}

variable "kafka" {
  description = "단일 Kafka EC2 모의 구성. 기존 입력을 null로 바꾸면 EC2와 로그가 있는 루트 볼륨이 삭제 대상입니다."
  type = object({
    ami_id                      = string
    instance_type               = optional(string)
    volume_size                 = optional(number)
    client_port                 = optional(number, 9092)
    client_security_group_ids   = optional(map(string), {})
    associate_public_ip_address = optional(bool, false)
  })
  default = null

  validation {
    condition     = var.kafka == null ? true : var.kafka.instance_type != null && var.kafka.volume_size != null
    error_message = "sandbox Kafka 모의 입력에 인스턴스 유형과 EBS 용량을 명시하세요."
  }

  validation {
    condition     = var.kafka == null ? true : !var.kafka.associate_public_ip_address
    error_message = "Kafka에 공인 IPv4 주소를 할당할 수 없습니다."
  }

  validation {
    condition = var.kafka == null ? true : alltrue([
      for id in values(var.kafka.client_security_group_ids) : id != local.eks_cluster_security_group_id
    ])
    error_message = "Kafka 접근에 EKS 공용 보안 그룹을 사용할 수 없습니다."
  }
}
