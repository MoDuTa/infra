mock_provider "aws" {}

variables {
  aws_account_id     = "000000000000"
  vpc_cidr           = "10.42.0.0/16"
  availability_zones = ["ap-northeast-2a", "ap-northeast-2c"]
  ecr                = { services = ["web", "inference"] }
}

# 승인표를 임의의 tfvars로 설정할 수 없으며, 요청이 없을 때는 승인 여부와 무관하게 비활성이다.
run "no_request_creates_no_publisher" {
  command = plan
  assert {
    condition = (
      var.github_ecr_publisher == null && length(module.github_ecr_publisher) == 0 &&
      output.github_ecr_publisher == null && length(output.ecr.repositories) == 2
    )
    error_message = "ECR과 승인 데이터만으로는 발행 권한을 생성할 수 없습니다."
  }
}

run "empty_approval_table_blocks_known_service" {
  command = plan
  override_module {
    target          = module.github_ecr_approvals
    override_during = plan
    outputs         = { approved_services_by_repository = {} }
  }
  variables {
    github_ecr_publisher = {
      create_provider        = true
      services_by_repository = { "MoDuTa/admin-web" = ["web"] }
    }
  }
  expect_failures = [var.github_ecr_publisher]
}

run "missing_approval_blocks_known_repository" {
  command = plan
  override_module {
    target          = module.github_ecr_approvals
    override_during = plan
    outputs         = { approved_services_by_repository = { "MoDuTa/ai-backend" = ["inference"] } }
  }
  variables {
    github_ecr_publisher = {
      create_provider        = true
      services_by_repository = { "MoDuTa/admin-web" = ["web"] }
    }
  }
  expect_failures = [var.github_ecr_publisher]
}
