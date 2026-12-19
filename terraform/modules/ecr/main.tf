resource "aws_ecr_repository" "this" {
  for_each = var.services

  name                 = "moduta/${var.environment}/${each.key}"
  image_tag_mutability = "IMMUTABLE"
  force_delete         = false

  encryption_configuration {
    encryption_type = "AES256"
  }

  # 이 저장소의 기본 검사만 요청한다. 계정의 레지스트리 필터와 Inspector는 변경하지 않는다.
  image_scanning_configuration {
    scan_on_push = true
  }

  tags = { Service = each.key }
}

resource "aws_ecr_lifecycle_policy" "untagged" {
  for_each = {
    for service, repo in aws_ecr_repository.this : service => repo
    if var.untagged_expiry_days != null
  }

  repository = each.value.name
  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "Expire untagged images by push age"
      selection = {
        tagStatus   = "untagged"
        countType   = "sinceImagePushed"
        countUnit   = "days"
        countNumber = var.untagged_expiry_days
      }
      action = { type = "expire" }
    }]
  })
}
