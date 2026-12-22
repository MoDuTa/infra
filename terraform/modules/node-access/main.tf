terraform {
  required_version = ">= 1.10.0, < 2.0.0"
}

locals {
  # 역할을 제거해도 이전 자동 규칙이 같은 키의 수동 규칙으로 남지 않도록 한다.
  node_client_keys = { for role in ["central", "seoul", "daejeon"] : role => "eks-node-${role}" }
}

variable "eks_enabled" {
  description = "현재 환경에서 EKS를 구성하는지 여부"
  type        = bool
  nullable    = false
}

variable "node_data_access" {
  description = "승인된 역할별 대상 서비스. 빈 집합은 SG 연결만 유지합니다."
  type        = map(set(string))
  default     = {}
  nullable    = false

  validation {
    condition     = var.eks_enabled || length(var.node_data_access) == 0
    error_message = "EKS가 비활성인 환경에서는 node_data_access를 비워 두세요."
  }

  validation {
    condition = alltrue([
      for role in keys(var.node_data_access) : contains(keys(local.node_client_keys), role)
    ])
    error_message = "데이터 접근용 SG는 central, seoul, daejeon에만 연결할 수 있습니다."
  }

  validation {
    condition = alltrue([
      for services in var.node_data_access : services == null ? false : alltrue([
        for service in services : try(contains(["rds", "redis", "kafka"], service), false)
      ])
    ])
    error_message = "rds, redis, kafka만 지정하세요. null 대신 빈 집합으로 접근을 회수하세요."
  }
}

variable "node_security_group_ids" {
  description = "EKS가 역할별로 만든 출발지 SG. ID는 계획 이후에 확정될 수 있습니다."
  type        = map(string)
  default     = {}
  nullable    = false

  validation {
    condition = (
      keys(var.node_security_group_ids) == keys(var.node_data_access) &&
      length(distinct(values(var.node_security_group_ids))) == length(var.node_security_group_ids) &&
      alltrue([for id in var.node_security_group_ids : can(regex("^sg-([0-9a-f]{8}|[0-9a-f]{17})$", id))])
    )
    error_message = "신청한 노드 그룹마다 서로 다른 전용 SG ID가 하나씩 필요합니다."
  }
}

variable "service_clients" {
  description = "기존 서비스별 수동 SG 맵. null은 서비스 비활성, 빈 맵은 서비스 활성 상태에서 수동 허용 없음입니다."
  type = object({
    rds   = optional(map(string))
    redis = optional(map(string))
    kafka = optional(map(string))
  })
  default  = {}
  nullable = false

  validation {
    condition = alltrue([
      for service, clients in var.service_clients : clients != null || alltrue([
        for targets in var.node_data_access : !contains(targets, service)
      ])
    ])
    error_message = "접근 대상 서비스가 비활성입니다. 서비스를 먼저 구성하거나 해당 접근을 제거하세요."
  }

  validation {
    condition = alltrue([
      for clients in var.service_clients : clients == null ? true : alltrue([
        for name in keys(clients) : !contains(values(local.node_client_keys), name)
      ])
    ])
    error_message = "노드 전용 자동 키(${join(", ", values(local.node_client_keys))})는 역할 제거 후에도 수동 SG 이름으로 사용할 수 없습니다."
  }

  validation {
    condition = alltrue([
      for clients in var.service_clients : clients == null ? true : (
        length(distinct(values(clients))) == length(clients) &&
        alltrue([for id in values(clients) : id == null ? false : !contains(values(var.node_security_group_ids), id)])
      )
    ])
    error_message = "수동 SG ID는 서비스 안에서 중복할 수 없습니다. null과 모든 노드 전용 SG ID는 수동 입력에서 제외하세요."
  }
}

output "client_security_group_ids" {
  description = "서비스별 수신 규칙의 고정 키와 출발지 SG ID"
  # for_each 키는 승인된 역할과 서비스로만 결정한다. 생성 전 ID는 값으로만 전달한다.
  value = {
    for service, clients in var.service_clients : service => merge(
      coalesce(clients, {}),
      { for role, services in var.node_data_access :
        local.node_client_keys[role] => var.node_security_group_ids[role] if contains(services, service)
      }
    )
  }
}
