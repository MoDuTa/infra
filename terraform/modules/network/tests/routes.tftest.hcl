mock_provider "aws" {}

variables {
  vpc_cidr           = "10.42.0.0/16"
  availability_zones = ["ap-northeast-2a", "ap-northeast-2c"]
  environment        = "demo"
  aws_region         = "ap-northeast-2"
  enable_nat         = true
}

run "sandbox_without_nat" {
  command = plan
  variables {
    environment        = "sandbox"
    aws_region         = "ap-southeast-2"
    availability_zones = ["ap-southeast-2b", "ap-southeast-2a"]
    enable_nat         = false
  }

  assert {
    condition = (
      length(aws_subnet.this) == 6 &&
      alltrue([for s in aws_subnet.this : !s.map_public_ip_on_launch && contains(var.availability_zones, s.availability_zone)]) &&
      length(aws_default_security_group.this.ingress) == 0 && length(aws_default_security_group.this.egress) == 0 &&
      length(aws_nat_gateway.this) == 0 && length(aws_eip.nat) == 0 &&
      length(aws_route.workload) == 0 && aws_route.public.destination_cidr_block == "0.0.0.0/0"
    )
    error_message = "sandbox의 인터넷 기본 경로는 퍼블릭 계층만 사용하며 NAT와 EIP를 만들지 않습니다."
  }
}

run "demo_single_nat_and_private_subnets" {
  command = plan

  assert {
    condition = (
      alltrue([for s in aws_subnet.this : contains(var.availability_zones, s.availability_zone)]) &&
      length(aws_nat_gateway.this) == 1 && length(aws_eip.nat) == 1 &&
      length(aws_route.workload) == 1 && one(aws_route.workload).destination_cidr_block == "0.0.0.0/0" &&
      aws_route.public.destination_cidr_block == "0.0.0.0/0"
    )
    error_message = "demo 워크로드는 NAT 한 대를 공유해야 합니다."
  }

  assert {
    condition = (
      length(aws_subnet.this) == 6 && alltrue([for s in aws_subnet.this : !s.map_public_ip_on_launch]) &&
      aws_vpc.this.enable_dns_support && aws_vpc.this.enable_dns_hostnames &&
      length(aws_default_security_group.this.ingress) == 0 && length(aws_default_security_group.this.egress) == 0
    )
    error_message = "VPC DNS를 켜고 서브넷 공인 IP 자동 할당과 기본 보안 그룹의 허용 규칙은 끕니다."
  }
}

# Terraform 1.10에서는 모의 리소스 ID가 이 단계에서만 확정된다. 상태는 메모리에만 저장한다.
run "isolated_data_routes" {
  command = apply

  assert {
    condition = (
      aws_route.public.gateway_id == aws_internet_gateway.this.id &&
      aws_route.public.route_table_id == aws_route_table.this["public"].id &&
      one(aws_nat_gateway.this).subnet_id == aws_subnet.this["public-0"].id &&
      one(aws_route.workload).nat_gateway_id == one(aws_nat_gateway.this).id &&
      one(aws_route.workload).route_table_id == aws_route_table.this["workload"].id &&
      length(aws_route_table.this["data"].route) == 0
    )
    error_message = "인터넷 게이트웨이는 퍼블릭, NAT는 워크로드 경로에만 연결해야 합니다."
  }

  assert {
    condition = alltrue(flatten([
      for i in [0, 1] : [
        for tier in ["data", "workload", "public"] : (
          aws_route_table_association.this["${tier}-${i}"].route_table_id == aws_route_table.this[tier].id &&
          aws_route_table_association.this["${tier}-${i}"].subnet_id == aws_subnet.this["${tier}-${i}"].id
        )
      ]
    ]))
    error_message = "두 AZ의 서브넷은 계층별 전용 라우팅 테이블에 연결해야 합니다."
  }
}

run "reject_sandbox_in_seoul" {
  command = plan
  variables {
    environment = "sandbox"
    enable_nat  = false
  }
  expect_failures = [var.aws_region]
}
