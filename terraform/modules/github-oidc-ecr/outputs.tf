output "publishers" {
  description = "GitHub 저장소별 발행 역할 ARN과 발행을 승인한 서비스별 ECR 저장소 ARN"
  value = {
    for repo, role in aws_iam_role.publisher : repo => {
      role_arn        = role.arn
      repository_arns = local.targets[repo]
    }
  }
  depends_on = [aws_iam_role_policy.publish]
}
