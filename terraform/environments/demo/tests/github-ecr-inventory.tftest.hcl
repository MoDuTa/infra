# 실제 demo 승인표, demo 루트, 발행 모듈을 차례로 검사한다. 공급자의 계산값만 모의한다.
mock_provider "aws" {
  mock_resource "aws_iam_openid_connect_provider" {
    defaults = { arn = "arn:aws:iam::000000000000:oidc-provider/token.actions.githubusercontent.com" }
  }
}

variables {
  aws_account_id     = "000000000000"
  vpc_cidr           = "10.42.0.0/16"
  availability_zones = ["ap-northeast-2a", "ap-northeast-2c"]
  ecr                = { services = ["gateway", "rental-central", "rental-regional", "prediction", "admin-web"] }
}

run "approved_inventory" {
  command = plan
  module {
    source = "./github-ecr-approvals"
  }

  assert {
    condition = (
      toset(keys(output.approved_services_by_repository)) == toset(["MoDuTa/backend", "MoDuTa/admin-web"]) &&
      length(output.approved_services_by_repository["MoDuTa/backend"]) == 19 &&
      toset(output.approved_services_by_repository["MoDuTa/backend"]) == toset([
        "gateway", "account", "tenant", "policy", "notification", "billing", "payment",
        "settlement", "mileage", "statistics", "simulator", "rental-central",
        "rental-regional", "station", "bike", "integration", "field-ops", "report", "prediction",
      ]) &&
      output.approved_services_by_repository["MoDuTa/admin-web"] == ["admin-web"]
    )
    error_message = "backend의 중앙 12종과 지역 7종, admin-web의 단일 키만 승인합니다."
  }

  assert {
    condition = (
      length(setintersection(output.approved_services_by_repository["MoDuTa/backend"], output.approved_services_by_repository["MoDuTa/admin-web"])) == 0 &&
      length(flatten(values(output.approved_services_by_repository))) == 20 &&
      length(distinct(flatten(values(output.approved_services_by_repository)))) == 20
    )
    error_message = "20개 키는 각 저장소 안에서도 저장소 사이에서도 중복될 수 없습니다."
  }
}

run "all_twenty_repositories_do_not_grant_access" {
  command = plan
  variables {
    ecr = {
      services = [
        "account", "billing", "gateway", "mileage", "notification", "payment", "policy",
        "rental-central", "settlement", "simulator", "statistics", "tenant", "bike", "field-ops",
        "integration", "prediction", "rental-regional", "report", "station", "admin-web",
      ]
    }
  }
  assert {
    condition = (
      module.github_ecr_approvals.approved_services_by_repository == run.approved_inventory.approved_services_by_repository &&
      toset(keys(output.ecr.repositories)) == toset(flatten(values(run.approved_inventory.approved_services_by_repository))) &&
      alltrue([for key, repo in output.ecr.repositories : repo.name == "moduta/demo/${key}"]) &&
      var.github_ecr_publisher == null && length(module.github_ecr_publisher) == 0 &&
      output.github_ecr_publisher == null && length(var.node_data_access) == 0
    )
    error_message = "20개 ECR과 승인표만으로는 OIDC 공급자·역할·정책과 노드 접근 권한을 만들 수 없습니다."
  }
}

run "reject_backend_admin_image" {
  command = plan
  variables {
    github_ecr_publisher = {
      create_provider        = true
      services_by_repository = { "MoDuTa/backend" = ["admin-web"] }
    }
  }
  expect_failures = [var.github_ecr_publisher]
}

run "reject_admin_gateway" {
  command = plan
  variables {
    github_ecr_publisher = {
      create_provider        = true
      services_by_repository = { "MoDuTa/admin-web" = ["gateway"] }
    }
  }
  expect_failures = [var.github_ecr_publisher]
}

run "reject_ai_prediction" {
  command = plan
  variables {
    github_ecr_publisher = {
      create_provider        = true
      services_by_repository = { "MoDuTa/ai-backend" = ["prediction"] }
    }
  }
  expect_failures = [var.github_ecr_publisher]
}

run "reject_unapproved_ai_repository" {
  command = plan
  variables {
    ecr = { services = ["inference"] }
    github_ecr_publisher = {
      create_provider        = true
      services_by_repository = { "MoDuTa/ai-backend" = ["inference"] }
    }
  }
  expect_failures = [var.github_ecr_publisher]
}

run "reject_mixed_request_as_a_whole" {
  command = plan
  variables {
    github_ecr_publisher = {
      create_provider        = true
      services_by_repository = { "MoDuTa/backend" = ["gateway", "admin-web"] }
    }
  }
  expect_failures = [var.github_ecr_publisher]
}

# 모의 적용의 ECR 계산 속성만 지정한다. 실제 발행 모듈은 demo ECR 출력으로 연결된다.
override_resource {
  target = module.ecr[0].aws_ecr_repository.this["gateway"]
  values = { arn = "arn:aws:ecr:ap-northeast-2:000000000000:repository/moduta/demo/gateway" }
}
override_resource {
  target = module.ecr[0].aws_ecr_repository.this["rental-central"]
  values = { arn = "arn:aws:ecr:ap-northeast-2:000000000000:repository/moduta/demo/rental-central" }
}
override_resource {
  target = module.ecr[0].aws_ecr_repository.this["rental-regional"]
  values = { arn = "arn:aws:ecr:ap-northeast-2:000000000000:repository/moduta/demo/rental-regional" }
}
override_resource {
  target = module.ecr[0].aws_ecr_repository.this["prediction"]
  values = { arn = "arn:aws:ecr:ap-northeast-2:000000000000:repository/moduta/demo/prediction" }
}
override_resource {
  target = module.ecr[0].aws_ecr_repository.this["admin-web"]
  values = { arn = "arn:aws:ecr:ap-northeast-2:000000000000:repository/moduta/demo/admin-web" }
}

run "grant_requested_subset" {
  command = apply
  variables {
    github_ecr_publisher = {
      create_provider = true
      services_by_repository = {
        "MoDuTa/backend"   = ["rental-regional"]
        "MoDuTa/admin-web" = ["admin-web"]
      }
    }
  }
  assert {
    condition = (
      toset(keys(output.github_ecr_publisher)) == toset(["MoDuTa/backend", "MoDuTa/admin-web"]) &&
      output.github_ecr_publisher["MoDuTa/backend"].repository_arns == { rental-regional = output.ecr.repositories.rental-regional.arn } &&
      output.github_ecr_publisher["MoDuTa/admin-web"].repository_arns == { admin-web = output.ecr.repositories.admin-web.arn }
    )
    error_message = "지역 Rental만 요청하면 중앙 Rental 권한이 없어야 하며, 승인하지 않은 AI 역할도 없어야 합니다."
  }
}

run "withdraw_admin_keep_backend" {
  command = apply
  variables {
    github_ecr_publisher = {
      create_provider        = true
      services_by_repository = { "MoDuTa/backend" = ["rental-regional"] }
    }
  }
  assert {
    condition = (
      output.github_ecr_publisher == { "MoDuTa/backend" = run.grant_requested_subset.github_ecr_publisher["MoDuTa/backend"] } &&
      output.ecr == run.grant_requested_subset.ecr
    )
    error_message = "관리자 웹 역할을 회수해도 backend 역할·대상과 ECR은 유지해야 합니다."
  }
}

run "restore_both" {
  command = apply
  variables {
    github_ecr_publisher = {
      create_provider = true
      services_by_repository = {
        "MoDuTa/backend"   = ["gateway", "prediction"]
        "MoDuTa/admin-web" = ["admin-web"]
      }
    }
  }
  assert {
    condition = (
      length(output.github_ecr_publisher) == 2 && output.ecr == run.grant_requested_subset.ecr &&
      toset(keys(output.github_ecr_publisher["MoDuTa/backend"].repository_arns)) == toset(["gateway", "prediction"])
    )
    error_message = "두 역할을 복원하면 backend는 요청한 gateway와 prediction만 발행할 수 있어야 합니다."
  }
}

run "withdraw_backend_keep_admin" {
  command = apply
  variables {
    github_ecr_publisher = {
      create_provider        = true
      services_by_repository = { "MoDuTa/admin-web" = ["admin-web"] }
    }
  }
  assert {
    condition = (
      output.github_ecr_publisher == { "MoDuTa/admin-web" = run.restore_both.github_ecr_publisher["MoDuTa/admin-web"] } &&
      output.ecr == run.grant_requested_subset.ecr
    )
    error_message = "backend 역할을 회수해도 관리자 웹 역할·대상과 ECR은 유지해야 합니다."
  }
}

# 발행 모듈의 실제 리소스와 JSON을 직접 대조한다. 위 승인표와 demo ECR 출력을 그대로 사용한다.
run "reject_approved_service_missing_from_ecr" {
  command = plan
  module {
    source = "../../modules/github-oidc-ecr"
  }
  variables {
    create_provider                 = true
    approved_services_by_repository = run.approved_inventory.approved_services_by_repository
    repository_arns                 = { for k, v in run.grant_requested_subset.ecr.repositories : k => v.arn }
    services_by_repository          = { "MoDuTa/backend" = ["station"] }
  }
  expect_failures = [var.services_by_repository]
}

run "reuse_without_another_provider" {
  command = plan
  module {
    source = "../../modules/github-oidc-ecr"
  }
  variables {
    create_provider                 = false
    existing_provider_arn           = "arn:aws:iam::000000000000:oidc-provider/token.actions.githubusercontent.com"
    approved_services_by_repository = run.approved_inventory.approved_services_by_repository
    repository_arns                 = { for k, v in run.grant_requested_subset.ecr.repositories : k => v.arn }
    services_by_repository          = { "MoDuTa/backend" = ["gateway", "prediction"] }
  }
  assert {
    condition = (
      length(aws_iam_openid_connect_provider.github) == 0 &&
      keys(aws_iam_role.publisher) == ["MoDuTa/backend"] &&
      keys(aws_iam_role_policy.publish) == ["MoDuTa/backend"] &&
      jsondecode(aws_iam_role.publisher["MoDuTa/backend"].assume_role_policy).Statement[0].Principal.Federated == var.existing_provider_arn &&
      toset(jsondecode(aws_iam_role_policy.publish["MoDuTa/backend"].policy).Statement[1].Resource) == toset([
        var.repository_arns["gateway"], var.repository_arns["prediction"]
      ])
    )
    error_message = "공급자를 재사용하면 새 공급자 없이 backend 역할 하나에 요청한 두 ARN만 부여해야 합니다."
  }
}

run "one_provider_two_independent_policies" {
  command = apply
  module {
    source = "../../modules/github-oidc-ecr"
  }
  variables {
    create_provider                 = true
    approved_services_by_repository = run.approved_inventory.approved_services_by_repository
    repository_arns                 = { for k, v in run.grant_requested_subset.ecr.repositories : k => v.arn }
    services_by_repository = {
      "MoDuTa/backend"   = ["rental-regional"]
      "MoDuTa/admin-web" = ["admin-web"]
    }
  }
  assert {
    condition = (
      length(aws_iam_openid_connect_provider.github) == 1 &&
      toset(keys(aws_iam_role.publisher)) == toset(["MoDuTa/backend", "MoDuTa/admin-web"]) &&
      keys(aws_iam_role_policy.publish) == keys(aws_iam_role.publisher) &&
      alltrue([for repo, role in aws_iam_role.publisher :
        role.name == "moduta-demo-github-ecr-${basename(repo)}" &&
        aws_iam_role_policy.publish[repo].role == role.name &&
        jsondecode(role.assume_role_policy).Statement[0].Principal.Federated == aws_iam_openid_connect_provider.github[0].arn
      ])
    )
    error_message = "공급자는 하나만 공유하고, 두 역할과 인라인 정책은 GitHub 저장소별로 분리해야 합니다."
  }
  assert {
    condition = alltrue([for repo, service in { "MoDuTa/backend" = "rental-regional", "MoDuTa/admin-web" = "admin-web" } :
      jsondecode(aws_iam_role_policy.publish[repo].policy) == {
        Version = "2012-10-17"
        Statement = [
          { Effect = "Allow", Action = "ecr:GetAuthorizationToken", Resource = "*" },
          {
            Effect = "Allow"
            Action = [
              "ecr:BatchCheckLayerAvailability", "ecr:InitiateLayerUpload", "ecr:UploadLayerPart",
              "ecr:CompleteLayerUpload", "ecr:PutImage", "ecr:BatchGetImage",
            ]
            Resource = ["arn:aws:ecr:ap-northeast-2:000000000000:repository/moduta/demo/${service}"]
          },
        ]
      }
    ])
    error_message = "토큰 조회만 전체 리소스를 사용하며 각 정책의 발행·확인 작업 6개는 요청한 단일 서비스 ARN으로 제한해야 합니다."
  }
}
