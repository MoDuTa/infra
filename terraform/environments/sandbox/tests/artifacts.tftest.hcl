mock_provider "aws" {}

variables {
  aws_account_id     = "111111111111"
  vpc_cidr           = "10.42.0.0/16"
  availability_zones = ["ap-southeast-2a", "ap-southeast-2c"]
}

run "storage_disabled_by_default" {
  command = plan
  assert {
    condition = (
      var.ecr == null && var.model_s3 == null &&
      length(module.ecr) == 0 && length(module.s3) == 0 &&
      output.ecr == null && output.model_s3 == null &&
      output.eks == null && length(module.iam) == 0 &&
      local.aws_region == "ap-southeast-2" && module.network.nat_gateway_count == 0 && !var.workload_egress_verified
    )
    error_message = "sandbox 기본값은 기존 리전과 네트워크만 구성해야 합니다."
  }
}

run "ecr_only" {
  command = plan
  variables {
    ecr = { services = ["rental", "gateway"] }
  }
  assert {
    condition = (
      length(output.ecr.repositories) == 2 &&
      output.ecr.repositories["rental"].name == "moduta/sandbox/rental" &&
      output.model_s3 == null && output.eks == null && length(module.iam) == 0
    )
    error_message = "ECR만 활성화할 때 버킷과 IAM·EKS를 생성하지 마세요."
  }
}

run "model_s3_only" {
  command = plan
  variables {
    model_s3 = {
      bucket_suffix  = "mockstore01"
      model_prefixes = { mileage = "models/mileage/" }
    }
  }
  assert {
    condition = (
      output.model_s3.bucket_name == "moduta-sandbox-models-mockstore01" &&
      output.model_s3.model_uris["mileage"] == "s3://moduta-sandbox-models-mockstore01/models/mileage/" &&
      output.ecr == null && output.eks == null && length(module.iam) == 0
    )
    error_message = "모델 버킷만 활성화할 때 지정한 환경의 모델 URI를 전달하세요."
  }
}

run "both_without_eks" {
  command = plan
  variables {
    ecr = { services = ["ai-backend"] }
    model_s3 = {
      bucket_suffix  = "mockstore01"
      model_prefixes = { seoul = "models/seoul/", daejeon = "models/daejeon/" }
    }
  }
  assert {
    condition = (
      output.ecr.repositories["ai-backend"].name == "moduta/sandbox/ai-backend" &&
      length(output.model_s3.model_uris) == 2 &&
      output.eks == null && length(module.iam) == 0 &&
      module.network.nat_gateway_count == 0 && !var.workload_egress_verified
    )
    error_message = "이미지와 모델을 함께 구성해도 EKS나 추가 네트워크가 필요하지 않습니다."
  }
}

run "both_with_eks" {
  command = plan
  variables {
    workload_egress_verified = true
    eks = {
      create_roles               = true
      admin_role_arn             = "arn:aws:iam::111111111111:role/ops/installer"
      operator_security_group_id = "sg-00000001"
    }
    ecr = { services = ["ai-backend"], untagged_expiry_days = 17 }
    model_s3 = {
      bucket_suffix                          = "mockstore01"
      model_prefixes                         = { seoul = "models/seoul/" }
      abort_incomplete_multipart_upload_days = 9
    }
  }
  assert {
    condition = (
      output.eks.cluster_name == "moduta-sandbox" && length(output.eks.node_groups) == 5 &&
      length(module.iam[0].managed_role_names) == 3 &&
      output.ecr.repositories["ai-backend"].name == "moduta/sandbox/ai-backend" &&
      output.model_s3.bucket_name == "moduta-sandbox-models-mockstore01" &&
      module.network.nat_gateway_count == 0
    )
    error_message = "EKS와 같이 활성화해도 노드 그룹, IAM 역할 수와 환경별 네트워크 구성을 유지하세요."
  }
}

run "reject_empty_services" {
  command = plan
  variables {
    ecr = { services = [] }
  }
  expect_failures = [var.ecr]
}

run "reject_empty_model_mapping" {
  command = plan
  variables {
    model_s3 = { bucket_suffix = "mockstore01", model_prefixes = {} }
  }
  expect_failures = [var.model_s3]
}
