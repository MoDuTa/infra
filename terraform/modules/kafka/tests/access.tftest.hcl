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

# 공급자가 계산하는 인스턴스·볼륨 ID와 규칙의 실제 연결은 모의 상태에서 확인한다.
run "sandbox_private_outputs_and_clients" {
  command = apply

  variables {
    environment                   = "sandbox"
    instance_type                 = "t3.small"
    volume_size                   = 20
    eks_cluster_security_group_id = "sg-00000099"
    client_security_group_ids     = { rental = "sg-00000002", station = "sg-00000003" }
  }

  override_resource {
    target = aws_security_group.this
    values = { id = "sg-00000004" }
  }

  override_resource {
    target = aws_instance.this
    values = {
      id                = "i-00000001"
      private_ip        = "10.42.0.30"
      private_dns       = "broker.example.invalid"
      availability_zone = "ap-southeast-2a"
    }
  }

  assert {
    condition = (
      output.instance_id == "i-00000001" && output.instance_type == "t3.small" &&
      output.private_ip == "10.42.0.30" && output.private_dns == "broker.example.invalid" &&
      output.availability_zone == "ap-southeast-2a" && output.subnet_id == var.subnet_id &&
      output.volume_id == aws_instance.this.root_block_device[0].volume_id && output.volume_id != "" &&
      output.volume_size == 20 && aws_instance.this.tags.Name == "moduta-sandbox-kafka" &&
      !aws_instance.this.associate_public_ip_address
    )
    error_message = "출력값은 한 대의 사설 EC2와 해당 루트 볼륨을 가리켜야 합니다."
  }

  assert {
    condition = (
      output.security_group_id == "sg-00000004" &&
      one(aws_instance.this.vpc_security_group_ids) == output.security_group_id &&
      tomap(output.client_security_group_ids) == var.client_security_group_ids &&
      alltrue([for name, rule in aws_vpc_security_group_ingress_rule.client : (
        rule.security_group_id == output.security_group_id &&
        rule.referenced_security_group_id == var.client_security_group_ids[name] &&
        rule.ip_protocol == "tcp" && rule.from_port == 9092 && rule.to_port == 9092 &&
        rule.cidr_ipv4 == null && rule.cidr_ipv6 == null && rule.prefix_list_id == null
      )])
    )
    error_message = "승인한 서비스별 SG에서만 Kafka 전용 SG의 TCP 9092에 접근할 수 있어야 합니다."
  }
}

run "reject_cluster_sg_under_service_name" {
  command = plan
  variables {
    eks_cluster_security_group_id = "sg-00000099"
    client_security_group_ids     = { rental = "sg-00000099", station = "sg-00000002" }
  }
  expect_failures = [aws_vpc_security_group_ingress_rule.client["rental"]]
}

run "reject_invalid_sg" {
  command = plan
  variables {
    client_security_group_ids = { rental = "sg-wrong" }
  }
  expect_failures = [var.client_security_group_ids]
}

run "reject_internet" {
  command = plan
  variables {
    client_security_group_ids = { rental = "0.0.0.0/0" }
  }
  expect_failures = [var.client_security_group_ids]
}

run "reject_whole_vpc" {
  command = plan
  variables {
    client_security_group_ids = { station = "10.42.0.0/16" }
  }
  expect_failures = [var.client_security_group_ids]
}

run "reject_duplicate_sg" {
  command = plan
  variables {
    client_security_group_ids = { rental = "sg-00000002", station = "sg-00000002" }
  }
  expect_failures = [var.client_security_group_ids]
}

run "reject_invalid_client_name" {
  command = plan
  variables {
    client_security_group_ids = { "test invalid" = "sg-00000002" }
  }
  expect_failures = [var.client_security_group_ids]
}

run "reject_ssh" {
  command = plan
  variables {
    client_port = 22
  }
  expect_failures = [var.client_port]
}

run "reject_controller_port" {
  command = plan
  variables {
    client_port = 9093
  }
  expect_failures = [var.client_port]
}

run "reject_invalid_client_port" {
  command = plan
  variables {
    client_port = 65536
  }
  expect_failures = [var.client_port]
}
