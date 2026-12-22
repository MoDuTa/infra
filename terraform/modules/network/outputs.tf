output "vpc_id" {
  description = "환경별 VPC ID"
  value       = aws_vpc.this.id
}

output "workload_subnet_ids" {
  description = "EKS와 내부 ALB에 사용할 프라이빗 서브넷 ID"
  value       = [for index in keys(module.layout.subnets) : aws_subnet.this["workload-${index}"].id]
  depends_on  = [aws_route_table_association.this, aws_route.workload, aws_default_security_group.this]
}

output "data_subnet_ids" {
  description = "RDS와 Redis에 사용할 격리 서브넷 ID"
  value       = [for index in keys(module.layout.subnets) : aws_subnet.this["data-${index}"].id]
  depends_on  = [aws_route_table_association.this, aws_default_security_group.this]
}

output "nat_gateway_count" {
  description = "환경별로 구성한 NAT Gateway 수"
  value       = length(aws_nat_gateway.this)
}

output "s3_gateway_endpoint_count" {
  description = "워크로드 라우팅 테이블이 공유하는 S3 Gateway Endpoint 수"
  value       = length(aws_vpc_endpoint.s3)
}
