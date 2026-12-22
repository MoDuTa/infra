output "role_arn" {
  description = "Controller의 Pod Identity 연결에 사용한 전용 IAM 역할 ARN"
  value       = aws_eks_pod_identity_association.controller.role_arn
}

output "security_group_id" {
  description = "두 Ingress에 명시해야 하는 ALB 전용 SG ID"
  value       = aws_security_group.frontend.id
  depends_on  = [aws_vpc_security_group_ingress_rule.target]
}
