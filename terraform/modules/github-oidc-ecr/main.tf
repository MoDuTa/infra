locals {
  issuer   = "token.actions.githubusercontent.com"
  audience = "sts.amazonaws.com"
  ref      = "refs/heads/main"

  # 저장소 조회와 OIDC 설정으로 확인한 ID다. 이름이 같은 새 저장소에 권한을 넘기지 않는다.
  owner_id = "356139991"
  repository_ids = {
    "MoDuTa/backend"    = "1456322366"
    "MoDuTa/admin-web"  = "1456322448"
    "MoDuTa/ai-backend" = "1471369359"
  }

  role_names = {
    for repo in keys(var.services_by_repository) : repo => "moduta-demo-github-ecr-${trimprefix(repo, "MoDuTa/")}"
  }
  targets = {
    for repo, services in var.services_by_repository : repo => {
      for key in services : key => var.repository_arns[key]
    }
  }
  provider_arn = var.create_provider ? aws_iam_openid_connect_provider.github[0].arn : var.existing_provider_arn
}

resource "aws_iam_openid_connect_provider" "github" {
  count = var.create_provider ? 1 : 0

  url            = "https://${local.issuer}"
  client_id_list = [local.audience]

  # 마지막 발행 역할을 회수해도 계정 공유 공급자가 함께 삭제되지 않도록 한다.
  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_iam_role" "publisher" {
  for_each = var.services_by_repository

  name = local.role_names[each.key]
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Federated = local.provider_arn }
      Action    = "sts:AssumeRoleWithWebIdentity"
      Condition = {
        StringEquals = {
          "${local.issuer}:aud"                 = local.audience
          "${local.issuer}:repository_owner_id" = local.owner_id
          "${local.issuer}:repository_id"       = local.repository_ids[each.key]
          "${local.issuer}:ref"                 = local.ref
          "${local.issuer}:sub"                 = "repo:MoDuTa@${local.owner_id}/${trimprefix(each.key, "MoDuTa/")}@${local.repository_ids[each.key]}:ref:${local.ref}"
        }
      }
    }]
  })
}

resource "aws_iam_role_policy" "publish" {
  for_each = var.services_by_repository

  name = "publish-approved-images"
  role = aws_iam_role.publisher[each.key].name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = "ecr:GetAuthorizationToken"
        Resource = "*"
      },
      {
        Effect = "Allow"
        Action = [
          "ecr:BatchCheckLayerAvailability",
          "ecr:InitiateLayerUpload",
          "ecr:UploadLayerPart",
          "ecr:CompleteLayerUpload",
          "ecr:PutImage",
          "ecr:BatchGetImage",
        ]
        Resource = values(local.targets[each.key])
      }
    ]
  })
}
