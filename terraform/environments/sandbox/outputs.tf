output "vpc_id" {
  description = "이 환경의 VPC ID"
  value       = module.network.vpc_id
}

output "workload_subnet_ids" {
  description = "EKS와 내부 ALB용 서브넷 ID"
  value       = module.network.workload_subnet_ids
}

output "data_subnet_ids" {
  description = "RDS와 Redis용 서브넷 ID"
  value       = module.network.data_subnet_ids
}

output "eks" {
  description = "공유 클러스터와 워커 정보. EKS 비활성 시 null"
  value       = one(module.eks)
}
