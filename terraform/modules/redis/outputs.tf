output "replication_group_id" {
  description = "Redis OSS 복제 그룹 ID"
  value       = aws_elasticache_replication_group.this.replication_group_id
}

output "arn" {
  description = "Redis OSS 복제 그룹 ARN"
  value       = aws_elasticache_replication_group.this.arn
}

output "primary_endpoint_address" {
  description = "TLS 연결에 사용할 Primary 주소"
  value       = aws_elasticache_replication_group.this.primary_endpoint_address
}

output "port" {
  description = "Redis 포트"
  value       = aws_elasticache_replication_group.this.port
}

output "subnet_group_name" {
  description = "데이터 전용 캐시 서브넷 그룹 이름"
  value       = aws_elasticache_replication_group.this.subnet_group_name
}

output "transit_encryption_enabled" {
  description = "전송 암호화 활성화 여부"
  value       = aws_elasticache_replication_group.this.transit_encryption_enabled
}

output "security_group_id" {
  description = "전용 보안 그룹 ID"
  value       = aws_security_group.this.id
}

output "client_security_group_ids" {
  description = "수신을 허용한 애플리케이션별 SG ID"
  value       = { for name, rule in aws_vpc_security_group_ingress_rule.client : name => rule.referenced_security_group_id }
}
