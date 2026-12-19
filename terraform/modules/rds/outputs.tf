output "identifier" {
  description = "DB 인스턴스 식별자"
  value       = aws_db_instance.this.identifier
}

output "arn" {
  description = "DB 인스턴스 ARN"
  value       = aws_db_instance.this.arn
}

output "address" {
  description = "TLS 호스트 이름 검증에 사용할 RDS 주소"
  value       = aws_db_instance.this.address
}

output "port" {
  description = "PostgreSQL 포트"
  value       = aws_db_instance.this.port
}

output "db_name" {
  description = "초기 데이터베이스 이름"
  value       = aws_db_instance.this.db_name
}

output "db_subnet_group_name" {
  description = "데이터 전용 DB 서브넷 그룹 이름"
  value       = aws_db_instance.this.db_subnet_group_name
}

output "security_group_id" {
  description = "전용 보안 그룹 ID"
  value       = aws_security_group.this.id
}

output "client_security_group_ids" {
  description = "수신을 허용한 애플리케이션별 SG ID"
  value       = { for name, rule in aws_vpc_security_group_ingress_rule.client : name => rule.referenced_security_group_id }
}
