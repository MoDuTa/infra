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

output "ecr" {
  description = "서비스별 Private ECR 정보. 비활성화하면 null"
  value       = one(module.ecr)
}

output "model_s3" {
  description = "AI 모델 전용 버킷 정보와 버전 상위 URI. 비활성화하면 null"
  value       = one(module.s3)
}
