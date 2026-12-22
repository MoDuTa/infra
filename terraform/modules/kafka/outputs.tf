output "instance_id" {
  description = "EKS 밖에 배치한 Kafka 전용 EC2 ID"
  value       = aws_instance.this.id
}

output "instance_type" {
  description = "Kafka 전용 EC2 인스턴스 유형"
  value       = aws_instance.this.instance_type
}

output "private_ip" {
  description = "브로커의 사설 IPv4 주소"
  value       = aws_instance.this.private_ip
}

output "private_dns" {
  description = "인증서와 advertised.listeners 대조용 사설 DNS 이름"
  value       = aws_instance.this.private_dns
}

output "availability_zone" {
  description = "인스턴스와 루트 볼륨이 위치한 가용 영역"
  value       = aws_instance.this.availability_zone
}

output "subnet_id" {
  description = "워크로드 프라이빗 서브넷 ID"
  value       = aws_instance.this.subnet_id
}

output "volume_id" {
  description = "로그와 KRaft 메타데이터를 보관하는 루트 볼륨 ID"
  value       = aws_instance.this.root_block_device[0].volume_id
}

output "volume_size" {
  description = "루트 볼륨의 총 크기(GiB)"
  value       = aws_instance.this.root_block_device[0].volume_size
}

output "client_port" {
  description = "Kafka 클라이언트 포트"
  value       = var.client_port
}

output "security_group_id" {
  description = "Kafka 전용 보안 그룹 ID"
  value       = aws_security_group.this.id
}

output "client_security_group_ids" {
  description = "수신을 허용한 애플리케이션별 SG ID"
  value       = { for name, rule in aws_vpc_security_group_ingress_rule.client : name => rule.referenced_security_group_id }
}
