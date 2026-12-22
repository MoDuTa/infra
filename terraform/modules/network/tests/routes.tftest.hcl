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
      length(aws_nat_gateway.this) == 0 && length(aws_eip.nat) == 0 && length(aws_vpc_endpoint.s3) == 0 &&
      length(aws_route_table.this) == 3 &&
      length(aws_route.workload) == 0 && aws_route.public.destination_cidr_block == "0.0.0.0/0"
    )
    error_message = "sandbox의 기본 경로는 퍼블릭에만 두고 NAT·EIP·S3 Endpoint는 만들지 않습니다."
  }
}

run "sandbox_shared_private_tables" {
  command = apply
  variables {
    environment        = "sandbox"
    aws_region         = "ap-southeast-2"
    availability_zones = ["ap-southeast-2b", "ap-southeast-2a"]
    enable_nat         = false
  }

  assert {
    condition = (
      aws_route.public.route_table_id == aws_route_table.this["public"].id &&
      aws_route.public.gateway_id == aws_internet_gateway.this.id &&
      length(aws_route_table.this["data"].route) == 0 && length(aws_route_table.this["workload"].route) == 0 &&
      alltrue([for key, subnet in aws_subnet.this :
        aws_route_table_association.this[key].subnet_id == subnet.id &&
        aws_route_table_association.this[key].route_table_id == aws_route_table.this[subnet.tags.Tier].id
      ])
    )
    error_message = "sandbox는 두 AZ가 계층별 테이블을 공유하고 workload와 data에는 외부 경로가 없어야 합니다."
  }
}

run "demo_zonal_nat_and_private_subnets" {
  command = plan

  assert {
    condition = (
      alltrue([for s in aws_subnet.this : contains(var.availability_zones, s.availability_zone)]) &&
      length(aws_nat_gateway.this) == 2 && length(aws_eip.nat) == 2 &&
      length(aws_route_table.this) == 4 && length(aws_route.workload) == 2 &&
      alltrue([for route in aws_route.workload : route.destination_cidr_block == "0.0.0.0/0"]) &&
      aws_route.public.destination_cidr_block == "0.0.0.0/0"
    )
    error_message = "demo의 두 AZ에 각각 NAT, EIP와 별도 워크로드 기본 경로를 구성하세요."
  }

  assert {
    condition = (
      aws_vpc.this.cidr_block == var.vpc_cidr && length(aws_subnet.this) == 6 &&
      alltrue([for key, s in aws_subnet.this : !s.map_public_ip_on_launch &&
        lookup(s.tags, "kubernetes.io/role/internal-elb", null) == (startswith(key, "workload-") ? "1" : null)
      ]) &&
      aws_vpc.this.enable_dns_support && aws_vpc.this.enable_dns_hostnames &&
      length(aws_default_security_group.this.ingress) == 0 && length(aws_default_security_group.this.egress) == 0
    )
    error_message = "VPC CIDR과 DNS를 유지하고 내부 ALB 태그는 워크로드에만 둡니다. 공인 IP 자동 할당과 기본 SG 허용 규칙은 끕니다."
  }
}

# Terraform 1.10에서는 모의 리소스 ID가 이 단계에서만 확정된다. 상태는 메모리에만 저장한다.
run "isolated_data_routes" {
  command = apply

  assert {
    condition = (
      aws_route.public.gateway_id == aws_internet_gateway.this.id &&
      aws_route.public.route_table_id == aws_route_table.this["public"].id &&
      length(distinct([for table in aws_route_table.this : table.id])) == 4 &&
      length(aws_route_table_association.this) == 6 &&
      length(aws_route_table.this["data"].route) == 0
    )
    error_message = "인터넷 게이트웨이는 퍼블릭, NAT는 워크로드 경로에만 연결해야 합니다."
  }

  assert {
    condition = alltrue(flatten([
      for i in [0, 1] : [
        for tier, table in { public = "public", data = "data", workload = ["workload", "workload-1"][i] } : (
          aws_route_table_association.this["${tier}-${i}"].route_table_id == aws_route_table.this[table].id &&
          aws_route_table_association.this["${tier}-${i}"].subnet_id == aws_subnet.this["${tier}-${i}"].id
        )
      ]
    ]))
    error_message = "두 AZ가 public·data를 각각 공유하고 workload-1만 두 번째 워크로드 테이블을 사용해야 합니다."
  }
}

run "same_zone_egress_in_input_order" {
  command = apply
  variables {
    availability_zones = ["ap-northeast-2d", "ap-northeast-2b"]
  }

  assert {
    condition = (
      length(distinct(aws_eip.nat[*].id)) == 2 && length(distinct(aws_nat_gateway.this[*].id)) == 2 &&
      length(distinct(aws_nat_gateway.this[*].subnet_id)) == 2 &&
      alltrue([for i, az in var.availability_zones :
        aws_subnet.this["public-${i}"].availability_zone == az &&
        aws_subnet.this["workload-${i}"].availability_zone == az &&
        aws_subnet.this["data-${i}"].availability_zone == az &&
        alltrue([for tier in ["public", "workload", "data"] :
          aws_subnet.this["${tier}-${i}"].cidr_block == module.layout.subnets[tostring(i)][tier]
        ]) &&
        aws_nat_gateway.this[i].subnet_id == aws_subnet.this["public-${i}"].id &&
        aws_nat_gateway.this[i].allocation_id == aws_eip.nat[i].id &&
        aws_route.workload[i].route_table_id == aws_route_table_association.this["workload-${i}"].route_table_id &&
        aws_route.workload[i].nat_gateway_id == aws_nat_gateway.this[i].id &&
        output.workload_subnet_ids[i] == aws_subnet.this["workload-${i}"].id &&
        output.data_subnet_ids[i] == aws_subnet.this["data-${i}"].id
      ])
    )
    error_message = "입력 순서대로 각 워크로드가 같은 AZ의 퍼블릭 서브넷에 있는 NAT와 고유 EIP를 사용해야 합니다."
  }
}

run "shared_s3_gateway_only_on_workload_tables" {
  command = apply

  assert {
    condition = (
      length(aws_vpc_endpoint.s3) == 1 && aws_vpc_endpoint.s3[0].vpc_id == aws_vpc.this.id &&
      aws_vpc_endpoint.s3[0].vpc_endpoint_type == "Gateway" &&
      aws_vpc_endpoint.s3[0].service_name == "com.amazonaws.ap-northeast-2.s3" &&
      aws_vpc_endpoint.s3[0].route_table_ids == toset([
        aws_route_table.this["workload"].id, aws_route_table.this["workload-1"].id
      ])
    )
    error_message = "서울 S3 Gateway Endpoint 한 개를 두 워크로드 테이블에만 연결하세요."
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

run "reject_sandbox_nat" {
  command = plan
  variables {
    environment        = "sandbox"
    aws_region         = "ap-southeast-2"
    availability_zones = ["ap-southeast-2b", "ap-southeast-2a"]
    enable_nat         = true
  }
  expect_failures = [var.enable_nat]
}

run "reject_demo_without_nat" {
  command = plan
  variables {
    enable_nat = false
  }
  expect_failures = [var.enable_nat]
}
