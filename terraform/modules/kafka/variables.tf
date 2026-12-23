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

variable "subnet_id" {
  description = "환경 네트워크의 첫 번째 워크로드 프라이빗 서브넷 ID"
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^subnet-([0-9a-f]{8}|[0-9a-f]{17})$", var.subnet_id))
    error_message = "워크로드 프라이빗 서브넷 ID를 지정하세요."
  }
}

variable "ami_id" {
  description = "현재 리전에서 승인된 Linux x86_64 AMI ID"
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^ami-([0-9a-f]{8}|[0-9a-f]{17})$", var.ami_id))
    error_message = "승인된 AMI의 정확한 ID를 지정하세요."
  }
}

variable "instance_type" {
  description = "승인된 x86_64 T3 인스턴스 유형"
  type        = string
  nullable    = false

  validation {
    condition = var.environment == "demo" ? var.instance_type == "t3.medium" : contains(
      ["t3.small", "t3.medium"], var.instance_type
    )
    error_message = "demo는 t3.medium, sandbox 모의 시험은 t3.small 또는 t3.medium만 사용하세요."
  }
}

variable "volume_size" {
  description = "OS와 Kafka가 함께 사용할 암호화 gp3 루트 볼륨의 총 크기(GiB)"
  type        = number
  nullable    = false

  validation {
    condition = var.environment == "demo" ? var.volume_size == 30 : (
      var.volume_size > 0 && var.volume_size <= 30 && floor(var.volume_size) == var.volume_size
    )
    error_message = "demo는 30GiB, sandbox 모의 시험은 AMI를 수용할 용량을 30GiB 이하 양의 정수로 지정하세요."
  }
}

variable "client_port" {
  description = "현재 검토 범위인 Kafka 클라이언트용 TCP 포트. 인증과 암호화는 브로커에서 별도 설정합니다."
  type        = number
  default     = 9092
  nullable    = false

  validation {
    condition     = var.client_port == 9092
    error_message = "클라이언트용 9092만 허용합니다. 컨트롤러나 SSH 포트는 열 수 없습니다."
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
