mock_provider "aws" {}

variables {
  bucket_suffix = "mockstore01"
  tenant_ids    = ["001", "002", "999"]
}

run "private_migration_bucket" {
  command = plan

  assert {
    condition = (
      output.bucket_name == "moduta-demo-migration-mockstore01" &&
      !aws_s3_bucket.migration.force_destroy &&
      aws_s3_bucket_public_access_block.migration.bucket == output.bucket_name &&
      aws_s3_bucket_public_access_block.migration.block_public_acls &&
      aws_s3_bucket_public_access_block.migration.ignore_public_acls &&
      aws_s3_bucket_public_access_block.migration.block_public_policy &&
      aws_s3_bucket_public_access_block.migration.restrict_public_buckets &&
      aws_s3_bucket_ownership_controls.migration.bucket == output.bucket_name &&
      aws_s3_bucket_ownership_controls.migration.rule[0].object_ownership == "BucketOwnerEnforced"
    )
    error_message = "이관 버킷의 공개 접근과 ACL을 차단하고 강제 삭제를 금지해야 합니다."
  }

  assert {
    condition = (
      aws_s3_bucket_server_side_encryption_configuration.migration.bucket == output.bucket_name &&
      one(aws_s3_bucket_server_side_encryption_configuration.migration.rule).apply_server_side_encryption_by_default[0].sse_algorithm == "AES256"
    )
    error_message = "이관 원본은 SSE-S3로 암호화해야 합니다."
  }

  assert {
    condition     = output.tenant_prefixes == { "001" = "001/", "002" = "002/", "999" = "999/" }
    error_message = "지자체 번호의 앞자리 0과 마지막 슬래시를 보존해야 합니다."
  }
}

run "https_only_and_provider_outputs" {
  command = apply

  override_resource {
    target = aws_s3_bucket.migration
    values = {
      arn           = "arn:aws:s3:::moduta-demo-migration-mockstore01"
      bucket_region = "ap-northeast-2"
    }
  }

  assert {
    condition = (
      output.bucket_arn == "arn:aws:s3:::moduta-demo-migration-mockstore01" &&
      output.bucket_region == "ap-northeast-2" &&
      aws_s3_bucket_policy.https_only.bucket == output.bucket_name &&
      one(jsondecode(aws_s3_bucket_policy.https_only.policy).Statement) == {
        Sid       = "DenyInsecureTransport"
        Effect    = "Deny"
        Principal = "*"
        Action    = "s3:*"
        Resource  = [output.bucket_arn, "${output.bucket_arn}/*"]
        Condition = { Bool = { "aws:SecureTransport" = "false" } }
      }
    )
    error_message = "실제 ARN과 리전을 출력하고 버킷과 모든 객체에서 HTTP를 거부해야 합니다."
  }
}

run "change_tenant_set" {
  command = plan

  variables {
    tenant_ids = ["002", "003"]
  }

  assert {
    condition = (
      output.bucket_name == run.private_migration_bucket.bucket_name &&
      output.tenant_prefixes == {
        "002" = run.private_migration_bucket.tenant_prefixes["002"]
        "003" = "003/"
      }
    )
    error_message = "001과 999를 제외하고 003을 추가하면 버킷 이름과 002 경로는 유지되고 003/ 경로만 추가되어야 합니다."
  }
}

run "keep_single_tenant" {
  command = plan

  variables {
    tenant_ids = ["002"]
  }

  assert {
    condition     = output.bucket_name == "moduta-demo-migration-mockstore01" && output.tenant_prefixes == { "002" = "002/" }
    error_message = "지자체가 바뀌어도 버킷 이름과 남은 지자체 경로는 같아야 합니다."
  }
}

run "reject_empty_tenants" {
  command = plan
  variables {
    tenant_ids = []
  }
  expect_failures = [var.tenant_ids]
}

run "reject_duplicate_tenants" {
  command = plan
  variables {
    tenant_ids = ["001", "001"]
  }
  expect_failures = [var.tenant_ids]
}

run "reject_null_tenant" {
  command = plan
  variables {
    tenant_ids = ["001", null]
  }
  expect_failures = [var.tenant_ids]
}

run "reject_zero_tenant" {
  command = plan
  variables {
    tenant_ids = ["000"]
  }
  expect_failures = [var.tenant_ids]
}

run "reject_short_tenant" {
  command = plan
  variables {
    tenant_ids = ["01"]
  }
  expect_failures = [var.tenant_ids]
}

run "reject_long_tenant" {
  command = plan
  variables {
    tenant_ids = ["1000"]
  }
  expect_failures = [var.tenant_ids]
}

run "reject_path_in_tenant" {
  command = plan
  variables {
    tenant_ids = ["001/../002"]
  }
  expect_failures = [var.tenant_ids]
}

run "reject_nondigit_tenant" {
  command = plan
  variables {
    tenant_ids = ["01*"]
  }
  expect_failures = [var.tenant_ids]
}

run "reject_invalid_suffix" {
  command = plan
  variables {
    bucket_suffix = "Bad.Name_01"
  }
  expect_failures = [var.bucket_suffix]
}

run "reject_short_suffix" {
  command = plan
  variables {
    bucket_suffix = "1234567"
  }
  expect_failures = [var.bucket_suffix]
}

run "reject_long_suffix" {
  command = plan
  variables {
    bucket_suffix = "123456789012345678901234567890123"
  }
  expect_failures = [var.bucket_suffix]
}
