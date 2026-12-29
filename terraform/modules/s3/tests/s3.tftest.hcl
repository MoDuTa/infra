mock_provider "aws" {}

variables {
  environment   = "demo"
  bucket_suffix = "mockstore01"
  model_prefixes = {
    seoul   = "models/seoul/"
    daejeon = "models/daejeon/"
    mileage = "models/mileage/"
  }
}

run "private_versioned_model_bucket" {
  command = plan
  assert {
    condition = (
      output.bucket_name == "moduta-demo-models-mockstore01" &&
      !aws_s3_bucket.models.force_destroy &&
      aws_s3_bucket_public_access_block.models.bucket == output.bucket_name &&
      aws_s3_bucket_public_access_block.models.block_public_acls &&
      aws_s3_bucket_public_access_block.models.ignore_public_acls &&
      aws_s3_bucket_public_access_block.models.block_public_policy &&
      aws_s3_bucket_public_access_block.models.restrict_public_buckets &&
      aws_s3_bucket_ownership_controls.models.bucket == output.bucket_name &&
      aws_s3_bucket_ownership_controls.models.rule[0].object_ownership == "BucketOwnerEnforced"
    )
    error_message = "모델 버킷의 공개 접근과 ACL을 차단하고 강제 삭제를 금지하세요."
  }
  assert {
    condition = (
      aws_s3_bucket_versioning.models.bucket == output.bucket_name &&
      aws_s3_bucket_versioning.models.versioning_configuration[0].status == "Enabled" &&
      aws_s3_bucket_server_side_encryption_configuration.models.bucket == output.bucket_name &&
      one(aws_s3_bucket_server_side_encryption_configuration.models.rule).apply_server_side_encryption_by_default[0].sse_algorithm == "AES256" &&
      length(aws_s3_bucket_lifecycle_configuration.incomplete) == 0
    )
    error_message = "기본 상태에서는 버전 관리와 SSE-S3만 켜고 자동 정리를 하지 않습니다."
  }
  assert {
    condition = output.model_uris == {
      seoul   = "s3://moduta-demo-models-mockstore01/models/seoul/"
      daejeon = "s3://moduta-demo-models-mockstore01/models/daejeon/"
      mileage = "s3://moduta-demo-models-mockstore01/models/mileage/"
    }
    error_message = "모델마다 독립된 URI가 필요합니다."
  }
}

run "demo_model_encryption" {
  command = plan
  assert {
    condition = (
      length(aws_s3_bucket_server_side_encryption_configuration.models.rule) == 1 &&
      alltrue([for rule in aws_s3_bucket_server_side_encryption_configuration.models.rule : (
        rule.blocked_encryption_types == tolist(["SSE-C"]) &&
        rule.bucket_key_enabled == false &&
        one(rule.apply_server_side_encryption_by_default).sse_algorithm == "AES256"
      )])
    )
    error_message = "모델 버킷은 단일 SSE-S3 규칙에서 SSE-C를 차단하고 버킷 키를 꺼야 합니다."
  }
}

run "custom_prefixes_and_incomplete_upload_cleanup" {
  command = plan
  variables {
    model_prefixes                         = { demand = "models/forecast/city-1/" }
    abort_incomplete_multipart_upload_days = 9
  }
  assert {
    condition = (
      output.model_uris["demand"] == "s3://moduta-demo-models-mockstore01/models/forecast/city-1/" &&
      one(aws_s3_bucket_lifecycle_configuration.incomplete).bucket == output.bucket_name &&
      alltrue([for rule in one(aws_s3_bucket_lifecycle_configuration.incomplete).rule : (
        rule.status == "Enabled" && rule.filter[0].prefix == "models/" &&
        rule.abort_incomplete_multipart_upload[0].days_after_initiation == 9 &&
        length(rule.expiration) == 0 && length(rule.noncurrent_version_expiration) == 0
      )])
    )
    error_message = "미완료 멀티파트만 중단하고 완료된 모든 모델 버전을 보존하세요."
  }
}

run "reject_invalid_bucket_characters" {
  command = plan
  variables {
    bucket_suffix = "Bad.Name_01"
  }
  expect_failures = [var.bucket_suffix]
}

run "reject_oversized_bucket" {
  command = plan
  variables {
    bucket_suffix = "thissuffixwouldmakethemodelbucketnamelongerthansixtythreecharacters"
  }
  expect_failures = [var.bucket_suffix]
}

run "reject_unknown_environment" {
  command = plan
  variables {
    environment = "staging"
  }
  expect_failures = [var.environment]
}

run "reject_shared_model_prefix" {
  command = plan
  variables {
    model_prefixes = { seoul = "models/shared/", daejeon = "models/shared/" }
  }
  expect_failures = [var.model_prefixes]
}

run "reject_nested_models" {
  command = plan
  variables {
    model_prefixes = { demand = "models/demand/", seoul = "models/demand/seoul/" }
  }
  expect_failures = [var.model_prefixes]
}

run "reject_non_model_prefix" {
  command = plan
  variables {
    model_prefixes = { seoul = "terraform/state/" }
  }
  expect_failures = [var.model_prefixes]
}

run "reject_prefix_traversal" {
  command = plan
  variables {
    model_prefixes = { seoul = "models/../other/" }
  }
  expect_failures = [var.model_prefixes]
}

run "reject_prefix_wildcard" {
  command = plan
  variables {
    model_prefixes = { seoul = "models/*/" }
  }
  expect_failures = [var.model_prefixes]
}

run "reject_prefix_without_room_for_manifest" {
  command = plan
  variables {
    model_prefixes = { seoul = "models/${join("", [for i in range(1014) : "a"])}/" }
  }
  expect_failures = [var.model_prefixes]
}

run "reject_invalid_abort_days" {
  command = plan
  variables {
    abort_incomplete_multipart_upload_days = 0
  }
  expect_failures = [var.abort_incomplete_multipart_upload_days]
}

# 정책의 두 Resource에 공급자가 반환한 버킷 ARN이 사용되는지 모의 값으로 확인한다.
run "sandbox_https_policy_and_outputs" {
  command = apply
  variables {
    environment = "sandbox"
  }
  override_resource {
    target = aws_s3_bucket.models
    values = {
      arn           = "arn:aws:s3:::moduta-sandbox-models-mockstore01"
      bucket_region = "ap-southeast-2"
    }
  }
  assert {
    condition = (
      output.bucket_name == "moduta-sandbox-models-mockstore01" &&
      output.bucket_arn == "arn:aws:s3:::moduta-sandbox-models-mockstore01" &&
      output.bucket_region == "ap-southeast-2" &&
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
    error_message = "해당 환경 버킷과 모든 객체의 HTTP 요청을 거부해야 합니다."
  }
  assert {
    condition = (
      length(aws_s3_bucket_server_side_encryption_configuration.models.rule) == 1 &&
      alltrue([for rule in aws_s3_bucket_server_side_encryption_configuration.models.rule : (
        rule.blocked_encryption_types == tolist(["SSE-C"]) &&
        rule.bucket_key_enabled == false &&
        one(rule.apply_server_side_encryption_by_default).sse_algorithm == "AES256"
      )])
    )
    error_message = "모델 버킷은 단일 SSE-S3 규칙에서 SSE-C를 차단하고 버킷 키를 꺼야 합니다."
  }
}
