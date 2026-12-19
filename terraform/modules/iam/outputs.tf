output "role_arns" {
  description = "EKS에 전달할 cluster, node, cni 역할 ARN"
  value       = var.create_roles ? { for key, role in aws_iam_role.this : key => role.arn } : var.existing_role_arns
  depends_on  = [aws_iam_role_policy_attachment.this]
}

output "managed_role_names" {
  description = "Terraform이 관리하는 역할 이름. 기존 역할을 사용할 때는 빈 맵입니다."
  value       = { for key, role in aws_iam_role.this : key => role.name }
}
