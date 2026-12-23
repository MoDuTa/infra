mock_provider "aws" {
  mock_resource "aws_iam_openid_connect_provider" {
    defaults = { arn = "arn:aws:iam::000000000000:oidc-provider/token.actions.githubusercontent.com" }
  }
}

variables {
  aws_account_id     = "000000000000"
  vpc_cidr           = "10.42.0.0/16"
  availability_zones = ["ap-northeast-2a", "ap-northeast-2c"]
  ecr                = { services = ["rental-central", "rental-regional", "web", "inference"] }
}

# ARN은 모의 적용 때만 주어진다. 계획 시점에는 저장소 키로 역할과 정책을 구분한다.
override_resource {
  target = module.ecr[0].aws_ecr_repository.this["rental-central"]
  values = { arn = "arn:aws:ecr:ap-northeast-2:000000000000:repository/moduta/demo/rental-central" }
}
override_resource {
  target = module.ecr[0].aws_ecr_repository.this["rental-regional"]
  values = { arn = "arn:aws:ecr:ap-northeast-2:000000000000:repository/moduta/demo/rental-regional" }
}
override_resource {
  target = module.ecr[0].aws_ecr_repository.this["web"]
  values = { arn = "arn:aws:ecr:ap-northeast-2:000000000000:repository/moduta/demo/web" }
}
override_resource {
  target = module.ecr[0].aws_ecr_repository.this["inference"]
  values = { arn = "arn:aws:ecr:ap-northeast-2:000000000000:repository/moduta/demo/inference" }
}

run "disabled_by_default" {
  command = plan
  variables {
    ecr = null
  }
  assert {
    condition = (
      var.github_ecr_publisher == null && length(module.github_ecr_publisher) == 0 &&
      output.github_ecr_publisher == null && output.ecr == null && length(var.node_data_access) == 0
    )
    error_message = "기본값에서 GitHub 공급자와 역할, 정책을 포함하는 모듈을 생성하면 안 됩니다."
  }
}

run "ecr_does_not_grant_access" {
  command = plan
  assert {
    condition     = length(output.ecr.repositories) == 4 && length(module.github_ecr_publisher) == 0 && output.github_ecr_publisher == null
    error_message = "ECR을 만들더라도 발행 권한은 별도 승인이 필요합니다."
  }
}

run "reject_without_ecr" {
  command = plan
  variables {
    ecr = null
    github_ecr_publisher = {
      create_provider        = true
      services_by_repository = { "MoDuTa/admin-web" = ["web"] }
    }
  }
  expect_failures = [var.github_ecr_publisher]
}

run "reject_null_mapping" {
  command = plan
  variables {
    github_ecr_publisher = {
      create_provider        = true
      services_by_repository = null
    }
  }
  expect_failures = [var.github_ecr_publisher]
}

run "reject_custom_trust_and_policy" {
  command = plan
  variables {
    github_ecr_publisher = {
      create_provider        = true
      services_by_repository = { "MoDuTa/admin-web" = ["web"] }
      sub                    = "repo:MoDuTa/*"
      policy                 = "{}"
      repository_arns        = { web = "*" }
    }
  }
  expect_failures = [var.github_ecr_publisher]
}

run "reject_service_key_coercion" {
  command = plan
  variables {
    ecr = { services = ["123"] }
    github_ecr_publisher = {
      create_provider        = true
      services_by_repository = { "MoDuTa/admin-web" = [123] }
    }
  }
  expect_failures = [var.github_ecr_publisher]
}

run "plan_without_known_arns_or_eks" {
  command = plan
  variables {
    github_ecr_publisher = {
      create_provider = true
      services_by_repository = {
        "MoDuTa/backend"    = ["rental-central", "rental-regional"]
        "MoDuTa/ai-backend" = ["inference"]
      }
    }
  }
  assert {
    condition = (
      output.eks == null && output.alb_controller == null && length(module.iam) == 0 &&
      length(output.github_ecr_publisher) == 2 && output.model_s3 == null &&
      toset(keys(output.github_ecr_publisher["MoDuTa/backend"].repository_arns)) == toset(["rental-central", "rental-regional"]) &&
      toset(keys(output.github_ecr_publisher["MoDuTa/ai-backend"].repository_arns)) == toset(["inference"])
    )
    error_message = "EKS와 무관하게 미확정 ARN으로도 역할별 승인 대상만 계획해야 합니다."
  }
}

run "reuse_provider_without_eks" {
  command = apply
  variables {
    github_ecr_publisher = {
      existing_provider_arn  = "arn:aws:iam::000000000000:oidc-provider/token.actions.githubusercontent.com"
      services_by_repository = { "MoDuTa/admin-web" = ["web"] }
    }
  }
  assert {
    condition = (
      length(output.github_ecr_publisher) == 1 &&
      output.github_ecr_publisher["MoDuTa/admin-web"].repository_arns == { web = output.ecr.repositories.web.arn } &&
      output.eks == null && length(module.iam) == 0
    )
    error_message = "기존 공급자 사용 시 ECR의 실제 web ARN만 노출해야 합니다."
  }
}

run "revoke_last_role_with_reused_provider" {
  command = apply
  assert {
    condition     = output.github_ecr_publisher == null && output.ecr == run.reuse_provider_without_eks.ecr
    error_message = "외부 공급자를 재사용한 마지막 역할을 제거해도 ECR은 유지해야 합니다."
  }
}

run "grant_three_roles" {
  command = apply
  variables {
    github_ecr_publisher = {
      create_provider = true
      services_by_repository = {
        "MoDuTa/backend"    = ["rental-central", "rental-regional"]
        "MoDuTa/admin-web"  = ["web"]
        "MoDuTa/ai-backend" = ["inference"]
      }
    }
  }
  assert {
    condition = (
      length(output.github_ecr_publisher) == 3 && output.ecr == run.reuse_provider_without_eks.ecr &&
      alltrue([for repo, services in var.github_ecr_publisher.services_by_repository :
        output.github_ecr_publisher[repo].repository_arns == {
          for key in services : key => output.ecr.repositories[key].arn
        }
      ])
    )
    error_message = "각 역할에 연결된 ARN은 승인한 ECR 모듈 출력과 일치해야 합니다."
  }
}

run "revoke_web_only" {
  command = apply
  variables {
    github_ecr_publisher = {
      create_provider = true
      services_by_repository = {
        "MoDuTa/backend"    = ["rental-central", "rental-regional"]
        "MoDuTa/ai-backend" = ["inference"]
      }
    }
  }
  assert {
    condition = (
      output.ecr == run.grant_three_roles.ecr &&
      output.github_ecr_publisher == { for repo, config in run.grant_three_roles.github_ecr_publisher : repo => config if repo != "MoDuTa/admin-web" }
    )
    error_message = "admin-web 역할만 회수하고 다른 두 역할과 ECR 전체를 유지해야 합니다."
  }
}

run "revoke_backend_only" {
  command = apply
  variables {
    github_ecr_publisher = {
      create_provider        = true
      services_by_repository = { "MoDuTa/ai-backend" = ["inference"] }
    }
  }
  assert {
    condition = (
      output.ecr == run.grant_three_roles.ecr &&
      output.github_ecr_publisher == { "MoDuTa/ai-backend" = run.grant_three_roles.github_ecr_publisher["MoDuTa/ai-backend"] }
    )
    error_message = "backend의 두 이미지 권한을 모두 회수해도 추론 역할과 ECR은 유지해야 합니다."
  }
}
