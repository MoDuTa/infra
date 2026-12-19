variables {
  aws_region         = "ap-northeast-2"
  vpc_cidr           = "10.42.0.0/16"
  availability_zones = ["ap-northeast-2a", "ap-northeast-2c"]
}

run "two_zones_and_six_subnets" {
  command = plan

  assert {
    condition = (
      output.subnets["0"].az == "ap-northeast-2a" &&
      output.subnets["1"].az == "ap-northeast-2c" &&
      output.subnets["0"].workload == "10.42.0.0/18" &&
      output.subnets["1"].workload == "10.42.64.0/18" &&
      output.subnets["0"].data == "10.42.128.0/24" &&
      output.subnets["1"].data == "10.42.129.0/24" &&
      output.subnets["0"].public == "10.42.192.0/24" &&
      output.subnets["1"].public == "10.42.193.0/24"
    )
    error_message = "두 AZ의 서브넷이 할당표와 다릅니다."
  }
}

run "smallest_allowed_network" {
  command = plan
  variables {
    vpc_cidr = "172.31.240.0/20"
  }
  assert {
    condition = (
      output.subnets["1"].workload == "172.31.244.0/22" &&
      output.subnets["0"].data == "172.31.248.0/28" &&
      output.subnets["1"].public == "172.31.252.16/28"
    )
    error_message = "가장 작은 허용 대역에서도 여섯 서브넷이 분리되어야 합니다."
  }
}

run "reject_duplicate_zones" {
  command = plan
  variables {
    availability_zones = ["ap-northeast-2a", "ap-northeast-2a"]
  }
  expect_failures = [var.availability_zones]
}

run "reject_other_region" {
  command = plan
  variables {
    availability_zones = ["ap-northeast-2a", "ap-northeast-1a"]
  }
  expect_failures = [var.availability_zones]
}

run "reject_public_range" {
  command = plan
  variables {
    vpc_cidr = "172.32.0.0/16"
  }
  expect_failures = [var.vpc_cidr]
}

run "reject_too_small" {
  command = plan
  variables {
    vpc_cidr = "10.0.0.0/21"
  }
  expect_failures = [var.vpc_cidr]
}

run "reject_host_bits" {
  command = plan
  variables {
    vpc_cidr = "192.168.1.101/16"
  }
  expect_failures = [var.vpc_cidr]
}

run "reject_invalid" {
  command = plan
  variables {
    vpc_cidr = "broken"
  }
  expect_failures = [var.vpc_cidr]
}

run "reject_ipv6" {
  command = plan
  variables {
    vpc_cidr = "fd00::/16"
  }
  expect_failures = [var.vpc_cidr]
}

run "reject_too_large" {
  command = plan
  variables {
    vpc_cidr = "10.0.0.0/15"
  }
  expect_failures = [var.vpc_cidr]
}

run "sydney_preserves_subnet_order" {
  command = plan
  variables {
    aws_region         = "ap-southeast-2"
    availability_zones = ["ap-southeast-2c", "ap-southeast-2a"]
  }
  assert {
    condition = (
      output.subnets["0"].az == "ap-southeast-2c" &&
      output.subnets["1"].az == "ap-southeast-2a" &&
      output.subnets["0"].workload == "10.42.0.0/18" &&
      output.subnets["1"].workload == "10.42.64.0/18" &&
      output.subnets["0"].data == "10.42.128.0/24" &&
      output.subnets["1"].data == "10.42.129.0/24" &&
      output.subnets["0"].public == "10.42.192.0/24" &&
      output.subnets["1"].public == "10.42.193.0/24"
    )
    error_message = "시드니에서도 입력 순서와 기존 서브넷 키·CIDR을 유지해야 합니다."
  }
}

run "reject_mixed_regions" {
  command = plan
  variables {
    aws_region         = "ap-southeast-2"
    availability_zones = ["ap-southeast-2a", "ap-northeast-2b"]
  }
  expect_failures = [var.availability_zones]
}

run "reject_duplicate_sydney_zones" {
  command = plan
  variables {
    aws_region         = "ap-southeast-2"
    availability_zones = ["ap-southeast-2a", "ap-southeast-2a"]
  }
  expect_failures = [var.availability_zones]
}

run "reject_local_zone" {
  command = plan
  variables {
    aws_region         = "ap-southeast-2"
    availability_zones = ["ap-southeast-2c", "ap-southeast-2-per-1a"]
  }
  expect_failures = [var.availability_zones]
}

run "reject_invalid_az" {
  command = plan
  variables {
    aws_region         = "ap-southeast-2"
    availability_zones = ["ap-southeast-2a", "ap-southeast-2d"]
  }
  expect_failures = [var.availability_zones]
}

run "reject_malformed_zone" {
  command = plan
  variables {
    aws_region         = "ap-southeast-2"
    availability_zones = ["ap-southeast-2b", "ap-southeast-2aa"]
  }
  expect_failures = [var.availability_zones]
}
