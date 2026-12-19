output "repositories" {
  description = "서비스별 Private ECR 이름, 이미지 주소, 저장소 ARN과 레지스트리 ID"
  value = { for service, repo in aws_ecr_repository.this : service => {
    name           = repo.name
    repository_url = repo.repository_url
    arn            = repo.arn
    registry_id    = repo.registry_id
  } }
}
