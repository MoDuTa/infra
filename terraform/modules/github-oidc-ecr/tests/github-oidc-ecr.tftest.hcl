mock_provider "aws" {
  mock_resource "aws_iam_openid_connect_provider" {
    defaults = { arn = "arn:aws:iam::000000000000:oidc-provider/token.actions.githubusercontent.com" }
  }
}

variables {
  aws_account_id        = "000000000000"
  create_provider       = false
  existing_provider_arn = "arn:aws:iam::000000000000:oidc-provider/token.actions.githubusercontent.com"
  repository_arns = {
    rental-central  = "arn:aws:ecr:ap-northeast-2:000000000000:repository/moduta/demo/rental-central"
    rental-regional = "arn:aws:ecr:ap-northeast-2:000000000000:repository/moduta/demo/rental-regional"
    web             = "arn:aws:ecr:ap-northeast-2:000000000000:repository/moduta/demo/web"
    inference       = "arn:aws:ecr:ap-northeast-2:000000000000:repository/moduta/demo/inference"
    unused          = "arn:aws:ecr:ap-northeast-2:000000000000:repository/moduta/demo/unused"
  }
  # 승인 데이터는 요청과 독립된 모의 입력이다.
  approved_services_by_repository = {
    "MoDuTa/backend"    = ["rental-central", "rental-regional"]
    "MoDuTa/admin-web"  = ["web"]
    "MoDuTa/ai-backend" = ["inference"]
  }
  services_by_repository = {
    "MoDuTa/backend"    = ["rental-regional", "rental-central"]
    "MoDuTa/admin-web"  = ["web"]
    "MoDuTa/ai-backend" = ["inference"]
  }
}

run "reuse_only_and_isolate_roles" {
  command = plan

  assert {
    condition = (
      length(aws_iam_openid_connect_provider.github) == 0 &&
      length(aws_iam_role.publisher) == 3 && length(aws_iam_role_policy.publish) == 3 &&
      alltrue([for repo, role in aws_iam_role.publisher :
        role.name == "moduta-demo-github-ecr-${split("/", repo)[1]}" &&
        aws_iam_role_policy.publish[repo].role == role.name
      ])
    )
    error_message = "기존 공급자를 관리하지 않고 서비스 저장소마다 별도 역할과 인라인 정책을 연결해야 합니다."
  }

  # 실제 생성할 정책 전체를 비교한다. 이름 전용 sub나 조건·주체·문장 추가도 허용하지 않는다.
  assert {
    condition = alltrue([for repo, id in {
      "MoDuTa/backend" = "1456322366", "MoDuTa/admin-web" = "1456322448", "MoDuTa/ai-backend" = "1471369359"
      } : jsondecode(aws_iam_role.publisher[repo].assume_role_policy) == {
      Version = "2012-10-17"
      Statement = [{
        Effect    = "Allow"
        Principal = { Federated = "arn:aws:iam::000000000000:oidc-provider/token.actions.githubusercontent.com" }
        Action    = "sts:AssumeRoleWithWebIdentity"
        Condition = {
          StringEquals = {
            "token.actions.githubusercontent.com:aud"                 = "sts.amazonaws.com"
            "token.actions.githubusercontent.com:repository_owner_id" = "356139991"
            "token.actions.githubusercontent.com:repository_id"       = id
            "token.actions.githubusercontent.com:ref"                 = "refs/heads/main"
            "token.actions.githubusercontent.com:sub"                 = "repo:MoDuTa@356139991/${basename(repo)}@${id}:ref:refs/heads/main"
          }
        }
      }]
      }
    ])
    error_message = "각 역할은 검증한 소유자·저장소 ID가 포함된 main subject와 STS audience 하나만 신뢰해야 합니다."
  }

  assert {
    condition = alltrue([for repo, services in {
      "MoDuTa/backend" = ["rental-central", "rental-regional"], "MoDuTa/admin-web" = ["web"], "MoDuTa/ai-backend" = ["inference"]
      } : alltrue([for doc in [jsondecode(aws_iam_role_policy.publish[repo].policy)] :
        toset(keys(doc)) == toset(["Statement", "Version"]) && doc.Version == "2012-10-17" &&
        length(doc.Statement) == 2 && doc.Statement[0] == {
          Effect = "Allow", Action = "ecr:GetAuthorizationToken", Resource = "*"
        } &&
        toset(keys(doc.Statement[1])) == toset(["Action", "Effect", "Resource"]) && doc.Statement[1].Effect == "Allow" &&
        length(doc.Statement[1].Action) == 6 && toset(doc.Statement[1].Action) == toset([
          "ecr:PutImage", "ecr:BatchGetImage", "ecr:BatchCheckLayerAvailability",
          "ecr:InitiateLayerUpload", "ecr:UploadLayerPart", "ecr:CompleteLayerUpload"
        ]) &&
        length(doc.Statement[1].Resource) == length(services) &&
        toset(doc.Statement[1].Resource) == toset([for key in services : "arn:aws:ecr:ap-northeast-2:000000000000:repository/moduta/demo/${key}"]) &&
        toset(keys(output.publishers[repo].repository_arns)) == toset(services)
      ])
    ])
    error_message = "토큰 조회 외에는 역할별로 지정한 ARN에만 발행 작업 6개가 정확히 있어야 합니다."
  }
}

# 아래는 합성 클레임과 생성된 StringEquals 조건의 비교다. 실제 STS 호출은 없다.
run "reject_mismatched_claims" {
  command = plan
  assert {
    condition = alltrue([for mismatch in [
      { key = "aud", value = "other.example" },
      { key = "repository_owner_id", value = "356139990" },
      { key = "repository_id", value = "1456322448" },
      { key = "ref", value = "refs/heads/develop" },
      { key = "sub", value = "repo:MoDuTa/backend:ref:refs/heads/main" },
      { key = "sub", value = "repo:fork@123/backend@456:ref:refs/heads/main" },
      { key = "sub", value = "repo:MoDuTa@356139991/admin-web@1456322448:ref:refs/heads/main" },
      { key = "sub", value = "repo:MoDuTa@356139991/backend@1456322366:ref:refs/heads/develop" },
      { key = "sub", value = "repo:MoDuTa@356139991/backend@1456322366:ref:refs/heads/feature/test" },
      { key = "sub", value = "repo:MoDuTa@356139991/backend@1456322366:ref:refs/tags/v1" },
      { key = "sub", value = "repo:MoDuTa@356139991/backend@1456322366:pull_request" },
      { key = "sub", value = "repo:MoDuTa@356139991/backend@1456322366:environment:demo" }
      ] : jsondecode(aws_iam_role.publisher["MoDuTa/backend"].assume_role_policy).Statement[0].Condition.StringEquals[
      "token.actions.githubusercontent.com:${mismatch.key}"
      ] != mismatch.value
    ])
    error_message = "다른 클레임으로 backend의 main 신뢰 조건을 충족할 수 없습니다."
  }
}

run "publish_only_requested_subset" {
  command = plan
  variables {
    services_by_repository = { "MoDuTa/backend" = ["rental-regional"] }
  }
  assert {
    condition = (
      length(aws_iam_role.publisher) == 1 && length(aws_iam_role_policy.publish) == 1 &&
      length(output.publishers) == 1 &&
      output.publishers["MoDuTa/backend"].repository_arns == {
        rental-regional = "arn:aws:ecr:ap-northeast-2:000000000000:repository/moduta/demo/rental-regional"
      } &&
      jsondecode(aws_iam_role_policy.publish["MoDuTa/backend"].policy).Statement[1].Resource == [
        "arn:aws:ecr:ap-northeast-2:000000000000:repository/moduta/demo/rental-regional"
      ]
    )
    error_message = "승인된 중앙 이미지와 다른 역할의 ARN까지 발행 정책이나 출력에 포함하면 안 됩니다."
  }
}

# 키가 모두 존재하는 상태에서 승인표를 고정하고 발행 요청만 변경한다.
run "reject_swapped_targets" {
  command = plan
  variables {
    services_by_repository = { "MoDuTa/admin-web" = ["inference"], "MoDuTa/ai-backend" = ["web"] }
  }
  expect_failures = [var.services_by_repository]
}

run "reject_web_publishing_inference" {
  command = plan
  variables {
    services_by_repository = { "MoDuTa/admin-web" = ["inference"] }
  }
  expect_failures = [var.services_by_repository]
}

run "reject_inference_publishing_web" {
  command = plan
  variables {
    services_by_repository = { "MoDuTa/ai-backend" = ["web"] }
  }
  expect_failures = [var.services_by_repository]
}

run "reject_backend_publishing_web" {
  command = plan
  variables {
    services_by_repository = { "MoDuTa/backend" = ["web"] }
  }
  expect_failures = [var.services_by_repository]
}

run "reject_backend_publishing_inference" {
  command = plan
  variables {
    services_by_repository = { "MoDuTa/backend" = ["inference"] }
  }
  expect_failures = [var.services_by_repository]
}

run "reject_mixed_request" {
  command = plan
  variables {
    services_by_repository = { "MoDuTa/backend" = ["rental-central", "web"] }
  }
  expect_failures = [var.services_by_repository]
}

run "reject_unapproved_key_in_existing_ecr" {
  command = plan
  variables {
    services_by_repository = { "MoDuTa/backend" = ["unused"] }
  }
  expect_failures = [var.services_by_repository]
}

run "reject_no_approvals" {
  command = plan
  variables {
    approved_services_by_repository = {}
  }
  expect_failures = [var.services_by_repository]
}

run "reject_missing_repository_approval" {
  command = plan
  variables {
    approved_services_by_repository = { "MoDuTa/backend" = ["rental-central", "rental-regional"], "MoDuTa/admin-web" = ["web"] }
  }
  expect_failures = [var.services_by_repository]
}

run "reject_duplicate_approval" {
  command = plan
  variables {
    services_by_repository = { "MoDuTa/admin-web" = ["web"] }
    approved_services_by_repository = {
      "MoDuTa/admin-web" = ["web"]
      "MoDuTa/backend"   = ["rental-central", "rental-regional", "rental-central"]
    }
  }
  expect_failures = [var.approved_services_by_repository]
}

run "reject_shared_approval" {
  command = plan
  variables {
    services_by_repository = { "MoDuTa/admin-web" = ["web"] }
    approved_services_by_repository = {
      "MoDuTa/admin-web" = ["web"]
      "MoDuTa/backend"   = ["rental-central", "rental-regional", "web"]
    }
  }
  expect_failures = [var.approved_services_by_repository]
}

run "reject_null_approval_list" {
  command = plan
  variables {
    services_by_repository = { "MoDuTa/admin-web" = ["web"] }
    approved_services_by_repository = {
      "MoDuTa/admin-web" = ["web"]
      "MoDuTa/backend"   = null
    }
  }
  expect_failures = [var.approved_services_by_repository]
}

run "reject_null_approval_key" {
  command = plan
  variables {
    services_by_repository = { "MoDuTa/admin-web" = ["web"] }
    approved_services_by_repository = {
      "MoDuTa/admin-web" = ["web"]
      "MoDuTa/backend"   = [null]
    }
  }
  expect_failures = [var.approved_services_by_repository]
}

run "reject_empty_approval_list" {
  command = plan
  variables {
    services_by_repository = { "MoDuTa/admin-web" = ["web"] }
    approved_services_by_repository = {
      "MoDuTa/admin-web" = ["web"]
      "MoDuTa/backend"   = []
    }
  }
  expect_failures = [var.approved_services_by_repository]
}

run "reject_empty_approval_key" {
  command = plan
  variables {
    services_by_repository = { "MoDuTa/admin-web" = ["web"] }
    approved_services_by_repository = {
      "MoDuTa/admin-web" = ["web"]
      "MoDuTa/backend"   = [""]
    }
  }
  expect_failures = [var.approved_services_by_repository]
}

run "reject_wildcard_approval" {
  command = plan
  variables {
    services_by_repository = { "MoDuTa/admin-web" = ["web"] }
    approved_services_by_repository = {
      "MoDuTa/admin-web" = ["web"]
      "MoDuTa/backend"   = ["*"]
    }
  }
  expect_failures = [var.approved_services_by_repository]
}

run "reject_unknown_approval_repository" {
  command = plan
  variables {
    services_by_repository = { "MoDuTa/admin-web" = ["web"] }
    approved_services_by_repository = {
      "MoDuTa/admin-web" = ["web"]
      "MoDuTa/infra"     = ["unused"]
    }
  }
  expect_failures = [var.approved_services_by_repository]
}

run "reject_noncanonical_approval" {
  command = plan
  variables {
    services_by_repository = { "MoDuTa/admin-web" = ["web"] }
    approved_services_by_repository = {
      "MoDuTa/admin-web" = ["web"]
      "MoDuTa/backend"   = ["Rental-Regional"]
    }
  }
  expect_failures = [var.approved_services_by_repository]
}

run "reject_bad_account" {
  command = plan
  variables {
    aws_account_id = "1234"
  }
  expect_failures = [var.aws_account_id]
}

run "reject_two_provider_modes" {
  command = plan
  variables {
    create_provider = true
  }
  expect_failures = [var.existing_provider_arn]
}

run "reject_missing_provider" {
  command = plan
  variables {
    existing_provider_arn = null
  }
  expect_failures = [var.existing_provider_arn]
}

run "reject_provider_wildcard" {
  command = plan
  variables {
    existing_provider_arn = "arn:aws:iam::*:oidc-provider/token.actions.githubusercontent.com"
  }
  expect_failures = [var.existing_provider_arn]
}

run "reject_other_provider_account" {
  command = plan
  variables {
    existing_provider_arn = "arn:aws:iam::111111111111:oidc-provider/token.actions.githubusercontent.com"
  }
  expect_failures = [var.existing_provider_arn]
}

run "reject_other_issuer" {
  command = plan
  variables {
    existing_provider_arn = "arn:aws:iam::000000000000:oidc-provider/example.com"
  }
  expect_failures = [var.existing_provider_arn]
}

run "reject_issuer_path" {
  command = plan
  variables {
    existing_provider_arn = "arn:aws:iam::000000000000:oidc-provider/token.actions.githubusercontent.com/"
  }
  expect_failures = [var.existing_provider_arn]
}

run "reject_malformed_arn" {
  command = plan
  variables {
    existing_provider_arn = "token.actions.githubusercontent.com"
  }
  expect_failures = [var.existing_provider_arn]
}

run "reject_empty_mapping" {
  command = plan
  variables {
    services_by_repository = {}
  }
  expect_failures = [var.services_by_repository]
}

run "reject_no_services" {
  command = plan
  variables {
    services_by_repository = { "MoDuTa/backend" = [] }
  }
  expect_failures = [var.services_by_repository]
}

run "reject_null_list" {
  command = plan
  variables {
    services_by_repository = { "MoDuTa/backend" = null }
  }
  expect_failures = [var.services_by_repository]
}

run "reject_mixed_null_request" {
  command = plan
  variables {
    services_by_repository = { "MoDuTa/backend" = null, "MoDuTa/admin-web" = ["web"] }
  }
  expect_failures = [var.services_by_repository]
}

run "reject_null_key" {
  command = plan
  variables {
    services_by_repository = { "MoDuTa/backend" = [null] }
  }
  expect_failures = [var.services_by_repository]
}

run "reject_unknown_key" {
  command = plan
  variables {
    repository_arns        = { web = "arn:aws:ecr:ap-northeast-2:000000000000:repository/moduta/demo/web" }
    services_by_repository = { "MoDuTa/backend" = ["rental-regional"] }
  }
  expect_failures = [var.services_by_repository]
}

run "reject_wildcard" {
  command = plan
  variables {
    services_by_repository = { "MoDuTa/backend" = ["*"] }
  }
  expect_failures = [var.services_by_repository]
}

run "reject_duplicate_service" {
  command = plan
  variables {
    services_by_repository = { "MoDuTa/backend" = ["rental-central", "rental-central"] }
  }
  expect_failures = [var.services_by_repository]
}

run "reject_shared_service" {
  command = plan
  variables {
    services_by_repository = { "MoDuTa/backend" = ["web"], "MoDuTa/admin-web" = ["web"] }
  }
  expect_failures = [var.services_by_repository]
}

run "reject_case_collision" {
  command = plan
  variables {
    services_by_repository = { "MoDuTa/backend" = ["rental-central"], "moduta/BACKEND" = ["rental-regional"] }
  }
  expect_failures = [var.services_by_repository]
}

run "reject_space" {
  command = plan
  variables {
    services_by_repository = { "MoDuTa/backend " = ["web"] }
  }
  expect_failures = [var.services_by_repository]
}

run "reject_other_org" {
  command = plan
  variables {
    services_by_repository = { "example/backend" = ["web"] }
  }
  expect_failures = [var.services_by_repository]
}

run "reject_unapproved_repo" {
  command = plan
  variables {
    services_by_repository = { "MoDuTa/infra" = ["web"] }
  }
  expect_failures = [var.services_by_repository]
}

run "reject_repo_pattern" {
  command = plan
  variables {
    services_by_repository = { "MoDuTa/*" = ["web"] }
  }
  expect_failures = [var.services_by_repository]
}

run "reject_other_ecr_account" {
  command = plan
  variables {
    repository_arns        = { web = "arn:aws:ecr:ap-northeast-2:111111111111:repository/moduta/demo/web" }
    services_by_repository = { "MoDuTa/admin-web" = ["web"] }
  }
  expect_failures = [var.repository_arns]
}

run "reject_different_region" {
  command = plan
  variables {
    repository_arns        = { web = "arn:aws:ecr:ap-southeast-2:000000000000:repository/moduta/demo/web" }
    services_by_repository = { "MoDuTa/admin-web" = ["web"] }
  }
  expect_failures = [var.repository_arns]
}

run "reject_wrong_key" {
  command = plan
  variables {
    repository_arns        = { web = "arn:aws:ecr:ap-northeast-2:000000000000:repository/moduta/demo/inference" }
    services_by_repository = { "MoDuTa/admin-web" = ["web"] }
  }
  expect_failures = [var.repository_arns]
}

run "reject_wildcard_arn" {
  command = plan
  variables {
    repository_arns        = { web = "arn:aws:ecr:ap-northeast-2:000000000000:repository/moduta/demo/*" }
    services_by_repository = { "MoDuTa/admin-web" = ["web"] }
  }
  expect_failures = [var.repository_arns]
}

run "reject_role_name_collision" {
  command = plan
  variables {
    reserved_role_arns = ["arn:aws:iam::000000000000:role/team/MODUTA-demo-github-ecr-backend"]
  }
  expect_failures = [var.reserved_role_arns]
}

run "create_one_shared_provider" {
  command = apply
  variables {
    create_provider       = true
    existing_provider_arn = null
  }
  assert {
    condition = (
      length(aws_iam_openid_connect_provider.github) == 1 &&
      aws_iam_openid_connect_provider.github[0].url == "https://token.actions.githubusercontent.com" &&
      toset(aws_iam_openid_connect_provider.github[0].client_id_list) == toset(["sts.amazonaws.com"]) &&
      length(output.publishers) == 3 &&
      alltrue([for repo, role in aws_iam_role.publisher :
        jsondecode(role.assume_role_policy).Statement[0].Principal.Federated == aws_iam_openid_connect_provider.github[0].arn &&
        output.publishers[repo].role_arn == role.arn
      ])
    )
    error_message = "세 역할은 같은 계정에서 새로 만든 GitHub 공급자 한 개를 공유해야 합니다."
  }
}

# 앞선 모의 상태에서 추론 역할과 backend의 중앙 이미지만 회수한다.
run "revoke_inference_and_narrow_backend" {
  command = apply
  variables {
    create_provider       = true
    existing_provider_arn = null
    services_by_repository = {
      "MoDuTa/backend"   = ["rental-regional"]
      "MoDuTa/admin-web" = ["web"]
    }
  }
  assert {
    condition = (
      length(aws_iam_openid_connect_provider.github) == 1 &&
      length(aws_iam_role.publisher) == 2 && length(aws_iam_role_policy.publish) == 2 &&
      !contains(keys(aws_iam_role_policy.publish), "MoDuTa/ai-backend") &&
      output.publishers["MoDuTa/admin-web"] == run.create_one_shared_provider.publishers["MoDuTa/admin-web"] &&
      output.publishers["MoDuTa/backend"].role_arn == run.create_one_shared_provider.publishers["MoDuTa/backend"].role_arn &&
      jsondecode(aws_iam_role_policy.publish["MoDuTa/backend"].policy).Statement[1].Resource == [
        "arn:aws:ecr:ap-northeast-2:000000000000:repository/moduta/demo/rental-regional"
      ]
    )
    error_message = "일부 권한 회수 시 공유 공급자와 나머지 역할을 유지하고 요청 목록에서 뺀 ARN을 정책에서 제거해야 합니다."
  }
}
