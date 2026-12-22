mock_provider "aws" {
  source = "./tests"
}

variables {
  environment   = "demo"
  vpc_id        = "vpc-00000001"
  subnet_id     = "subnet-00000001"
  ami_id        = "ami-00000000000000001"
  instance_type = "t3.medium"
  volume_size   = 30
}

run "demo_private_broker" {
  command = plan

  assert {
    condition = (
      one(data.aws_ami.approved.filter).name == "image-id" &&
      one(one(data.aws_ami.approved.filter).values) == var.ami_id &&
      aws_instance.this.ami == var.ami_id && aws_instance.this.user_data == null &&
      aws_instance.this.instance_type == "t3.medium" &&
      aws_instance.this.tags.Name == "moduta-demo-kafka" &&
      aws_instance.this.subnet_id == var.subnet_id &&
      !aws_instance.this.associate_public_ip_address && !aws_instance.this.monitoring &&
      aws_instance.this.credit_specification[0].cpu_credits == "standard" &&
      aws_instance.this.metadata_options[0].http_tokens == "required" &&
      aws_instance.this.metadata_options[0].http_put_response_hop_limit == 1
    )
    error_message = "승인한 AMI로 사설 T3 한 대에 IMDSv2와 표준 CPU 크레딧을 적용하세요."
  }

  assert {
    condition = (
      length(aws_instance.this.root_block_device) == 1 && length(aws_instance.this.ebs_block_device) == 0 &&
      aws_instance.this.root_block_device[0].volume_type == "gp3" && output.volume_size == 30 &&
      aws_instance.this.root_block_device[0].encrypted && aws_instance.this.root_block_device[0].delete_on_termination &&
      aws_instance.this.root_block_device[0].iops == 3000 && aws_instance.this.root_block_device[0].throughput == 125
    )
    error_message = "demo는 종료 시 삭제되는 암호화 gp3 30GiB 하나에 기본 성능만 사용하세요."
  }

  assert {
    condition = (
      aws_security_group.this.vpc_id == var.vpc_id && length(aws_security_group.this.egress) == 0 &&
      length(aws_vpc_security_group_ingress_rule.client) == 0 && length(output.client_security_group_ids) == 0 &&
      output.client_port == 9092
    )
    error_message = "기본 수신과 신규 송신을 열지 마세요."
  }
}

run "reject_unsupported_instance" {
  command = plan
  variables {
    instance_type = "t3.large"
  }
  expect_failures = [var.instance_type]
}

run "reject_smaller_demo_instance" {
  command = plan
  variables {
    instance_type = "t3.small"
  }
  expect_failures = [var.instance_type]
}

run "reject_demo_over_budget" {
  command = plan
  variables {
    volume_size = 31
  }
  expect_failures = [var.volume_size]
}

run "reject_demo_under_budget" {
  command = plan
  variables {
    volume_size = 20
  }
  expect_failures = [var.volume_size]
}

run "reject_malformed_ami" {
  command = plan
  variables {
    ami_id = "ami-NOT-APPROVED"
  }
  expect_failures = [var.ami_id]
}

run "reject_malformed_vpc" {
  command = plan
  variables {
    vpc_id = "vpc-xyz"
  }
  expect_failures = [var.vpc_id]
}

run "reject_malformed_subnet" {
  command = plan
  variables {
    subnet_id = "10.0.0.0/24"
  }
  expect_failures = [var.subnet_id]
}

run "reject_sandbox_arm_instance" {
  command = plan
  variables {
    environment   = "sandbox"
    instance_type = "t4g.small"
  }
  expect_failures = [var.instance_type]
}

run "reject_sandbox_excess_storage" {
  command = plan
  variables {
    environment = "sandbox"
    volume_size = 31
  }
  expect_failures = [var.volume_size]
}

run "reject_fractional_storage" {
  command = plan
  variables {
    environment = "sandbox"
    volume_size = 20.5
  }
  expect_failures = [var.volume_size]
}

run "reject_root_below_ami_minimum" {
  command = plan
  variables {
    environment = "sandbox"
    volume_size = 7
  }
  expect_failures = [data.aws_ami.approved]
}

# override_data는 공통 기본값도 대체한다. 검사할 속성 이외에는 정상 AMI 값을 명시한다.
run "reject_arm_image" {
  command = plan
  override_data {
    target = data.aws_ami.approved
    values = {
      id                  = "ami-00000000000000001"
      state               = "available"
      architecture        = "arm64"
      platform            = ""
      platform_details    = "Linux/UNIX"
      virtualization_type = "hvm"
      ena_support         = true
      product_codes       = []
      root_device_type    = "ebs"
      root_device_name    = "/dev/xvda"
      block_device_mappings = [{
        device_name  = "/dev/xvda"
        ebs          = { volume_size = "8" }
        no_device    = ""
        virtual_name = ""
      }]
    }
  }
  expect_failures = [data.aws_ami.approved]
}

run "reject_windows_image" {
  command = plan
  override_data {
    target = data.aws_ami.approved
    values = {
      id                  = "ami-00000000000000001"
      state               = "available"
      architecture        = "x86_64"
      platform            = "windows"
      platform_details    = "Windows"
      virtualization_type = "hvm"
      ena_support         = true
      product_codes       = []
      root_device_type    = "ebs"
      root_device_name    = "/dev/xvda"
      block_device_mappings = [{
        device_name  = "/dev/xvda"
        ebs          = { volume_size = "8" }
        no_device    = ""
        virtual_name = ""
      }]
    }
  }
  expect_failures = [data.aws_ami.approved]
}

run "reject_instance_store" {
  command = plan
  override_data {
    target = data.aws_ami.approved
    values = {
      id                  = "ami-00000000000000001"
      state               = "available"
      architecture        = "x86_64"
      platform            = ""
      platform_details    = "Linux/UNIX"
      virtualization_type = "hvm"
      ena_support         = true
      product_codes       = []
      root_device_type    = "instance-store"
      root_device_name    = "/dev/xvda"
      block_device_mappings = [{
        device_name  = "/dev/xvda"
        ebs          = { volume_size = "8" }
        no_device    = ""
        virtual_name = ""
      }]
    }
  }
  expect_failures = [data.aws_ami.approved]
}

run "reject_ami_with_extra_disk" {
  command = plan
  override_data {
    target = data.aws_ami.approved
    values = {
      id                  = "ami-00000000000000001"
      state               = "available"
      architecture        = "x86_64"
      platform            = ""
      platform_details    = "Linux/UNIX"
      virtualization_type = "hvm"
      ena_support         = true
      product_codes       = []
      root_device_type    = "ebs"
      root_device_name    = "/dev/xvda"
      block_device_mappings = [for device in ["/dev/xvda", "/dev/xvdb"] : {
        device_name  = device
        ebs          = { volume_size = "8" }
        no_device    = ""
        virtual_name = ""
      }]
    }
  }
  expect_failures = [data.aws_ami.approved]
}

# Provider 6.25.0은 응답에 EBS VolumeSize가 없으면 문자열 "0"으로 변환한다.
run "reject_unknown_root_size" {
  command = plan
  override_data {
    target = data.aws_ami.approved
    values = {
      id                  = "ami-00000000000000001"
      state               = "available"
      architecture        = "x86_64"
      platform            = ""
      platform_details    = "Linux/UNIX"
      virtualization_type = "hvm"
      ena_support         = true
      product_codes       = []
      root_device_type    = "ebs"
      root_device_name    = "/dev/xvda"
      block_device_mappings = [{
        device_name  = "/dev/xvda"
        ebs          = { volume_size = "0" }
        no_device    = ""
        virtual_name = ""
      }]
    }
  }
  expect_failures = [data.aws_ami.approved]
}

run "reject_empty_root_names" {
  command = plan
  override_data {
    target = data.aws_ami.approved
    values = {
      id                  = "ami-00000000000000001"
      state               = "available"
      architecture        = "x86_64"
      platform            = ""
      platform_details    = "Linux/UNIX"
      virtualization_type = "hvm"
      ena_support         = true
      product_codes       = []
      root_device_type    = "ebs"
      root_device_name    = ""
      block_device_mappings = [{
        device_name  = ""
        ebs          = { volume_size = "8" }
        no_device    = ""
        virtual_name = ""
      }]
    }
  }
  expect_failures = [data.aws_ami.approved]
}

run "reject_non_root_mapping" {
  command = plan
  override_data {
    target = data.aws_ami.approved
    values = {
      id                  = "ami-00000000000000001"
      state               = "available"
      architecture        = "x86_64"
      platform            = ""
      platform_details    = "Linux/UNIX"
      virtualization_type = "hvm"
      ena_support         = true
      product_codes       = []
      root_device_type    = "ebs"
      root_device_name    = "/dev/xvda"
      block_device_mappings = [{
        device_name  = "/dev/xvdb"
        ebs          = { volume_size = "8" }
        no_device    = ""
        virtual_name = ""
      }]
    }
  }
  expect_failures = [data.aws_ami.approved]
}
