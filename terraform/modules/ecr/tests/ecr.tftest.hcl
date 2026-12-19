mock_provider "aws" {}

variables {
  environment = "demo"
  services    = ["gateway", "rental"]
}

run "private_repositories_by_service" {
  command = plan
  assert {
    condition = (
      length(aws_ecr_repository.this) == 2 &&
      toset(keys(output.repositories)) == var.services &&
      alltrue([for service, repo in aws_ecr_repository.this : (
        repo.name == "moduta/demo/${service}" &&
        output.repositories[service].name == repo.name &&
        repo.tags["Service"] == service && !repo.force_delete &&
        repo.image_tag_mutability == "IMMUTABLE" &&
        repo.encryption_configuration[0].encryption_type == "AES256" &&
        repo.image_scanning_configuration[0].scan_on_push
      )])
    )
    error_message = "서비스마다 암호화, 태그 불변성, 푸시 검사와 삭제 보호를 설정하세요."
  }
  assert {
    condition     = length(aws_ecr_lifecycle_policy.untagged) == 0
    error_message = "기본 설정이 이미지를 만료시키면 안 됩니다."
  }
}

run "add_service_without_regional_copies" {
  command = plan
  variables {
    services = ["gateway", "rental", "ai-backend", "rental"]
  }
  assert {
    condition = (
      length(aws_ecr_repository.this) == 3 &&
      output.repositories["rental"].name == "moduta/demo/rental" &&
      output.repositories["ai-backend"].name == "moduta/demo/ai-backend"
    )
    error_message = "서비스 식별자가 같으면 이미지를 공유하고 새 서비스만 저장소를 추가하세요."
  }
}

run "expire_only_untagged_when_requested" {
  command = plan
  variables {
    untagged_expiry_days = 17
  }
  assert {
    condition = (
      length(aws_ecr_lifecycle_policy.untagged) == 2 &&
      alltrue([for service, policy in aws_ecr_lifecycle_policy.untagged : (
        policy.repository == aws_ecr_repository.this[service].name &&
        one(jsondecode(policy.policy).rules).selection == {
          tagStatus   = "untagged"
          countType   = "sinceImagePushed"
          countUnit   = "days"
          countNumber = 17
        } &&
        one(jsondecode(policy.policy).rules).action == { type = "expire" }
      )])
    )
    error_message = "선택한 푸시 경과 일수에만 태그 없는 이미지를 만료하세요."
  }
}

run "reject_service_path" {
  command = plan
  variables {
    services = ["seoul/rental"]
  }
  expect_failures = [var.services]
}

run "reject_invalid_service_name" {
  command = plan
  variables {
    services = ["Admin Web"]
  }
  expect_failures = [var.services]
}

run "reject_overlong_repository_name" {
  command = plan
  variables {
    services = [join("", [for i in range(245) : "a"])]
  }
  expect_failures = [var.services]
}

run "reject_unapproved_environment" {
  command = plan
  variables {
    environment = "prod"
  }
  expect_failures = [var.environment]
}

run "reject_fractional_expiry" {
  command = plan
  variables {
    untagged_expiry_days = 1.5
  }
  expect_failures = [var.untagged_expiry_days]
}

run "reject_immediate_expiry" {
  command = plan
  variables {
    untagged_expiry_days = 0
  }
  expect_failures = [var.untagged_expiry_days]
}

# Terraform 1.10에서도 공급자가 계산하는 필드를 확인할 수 있도록 메모리 안에서만 적용한다.
run "sandbox_repository_outputs" {
  command = apply
  variables {
    environment = "sandbox"
    services    = ["rental"]
  }
  override_resource {
    target = aws_ecr_repository.this["rental"]
    values = {
      arn            = "arn:aws:ecr:ap-southeast-2:111111111111:repository/moduta/sandbox/rental"
      repository_url = "111111111111.dkr.ecr.ap-southeast-2.amazonaws.com/moduta/sandbox/rental"
      registry_id    = "111111111111"
    }
  }
  assert {
    condition = output.repositories["rental"] == {
      name           = "moduta/sandbox/rental"
      arn            = "arn:aws:ecr:ap-southeast-2:111111111111:repository/moduta/sandbox/rental"
      repository_url = "111111111111.dkr.ecr.ap-southeast-2.amazonaws.com/moduta/sandbox/rental"
      registry_id    = "111111111111"
    }
    error_message = "sandbox의 실제 발행 대상에 필요한 필드를 서비스 키로 전달하세요."
  }
}
