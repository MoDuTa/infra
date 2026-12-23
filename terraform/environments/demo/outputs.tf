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

output "alb_controller" {
  description = "승인 후 Controller와 Ingress 렌더링에 사용할 연결 정보. 비활성 시 null"
  value = one([for controller in module.alb_controller : {
    cluster_name        = module.eks[0].cluster_name
    region              = local.aws_region
    vpc_id              = module.network.vpc_id
    workload_subnet_ids = module.network.workload_subnet_ids
    security_group_id   = controller.security_group_id
    role_arn            = controller.role_arn
  }])
}

output "ecr" {
  description = "서비스별 Private ECR 정보. 비활성화하면 null"
  value       = one(module.ecr)
}

output "github_ecr_publisher" {
  description = "GitHub 저장소별 발행 역할과 승인된 ECR 저장소의 ARN. 비활성 시 null"
  value       = one(module.github_ecr_publisher[*].publishers)
}

output "model_s3" {
  description = "AI 모델 전용 버킷 정보와 버전 상위 URI. 비활성화하면 null"
  value       = one(module.s3)
}

output "rds" {
  description = "관리자 인증 정보를 제외한 PostgreSQL 접속 대상과 보안 그룹. 비활성 시 null"
  value       = one(module.rds)
}

output "redis" {
  description = "인증 정보를 제외한 Redis OSS 접속 대상과 보안 그룹. 비활성 시 null"
  value       = one(module.redis)
}

output "kafka" {
  description = "Kafka 전용 EC2와 암호화 볼륨, 사설 접속 대상과 승인 SG. 비활성 시 null"
  value       = one(module.kafka)
}
