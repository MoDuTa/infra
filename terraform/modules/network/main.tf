terraform {
  required_version = ">= 1.10.0, < 2.0.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 6.25.0"
    }
  }
}

module "layout" {
  source             = "./layout"
  aws_region         = var.aws_region
  vpc_cidr           = var.vpc_cidr
  availability_zones = var.availability_zones
}

locals {
  prefix = "moduta-${var.environment}"
  tiers  = toset(["public", "workload", "data"])
  # 첫 AZ와 sandbox는 기존 라우팅 테이블 주소를 유지한다.
  workload_table_keys = ["workload", var.enable_nat ? "workload-1" : "workload"]
  subnets = merge([
    for index, zone in module.layout.subnets : {
      for tier in local.tiers : "${tier}-${index}" => {
        tier        = tier
        az          = zone.az
        cidr        = zone[tier]
        route_table = tier == "workload" ? local.workload_table_keys[index] : tier
      }
    }
  ]...)
}

resource "aws_vpc" "this" {
  cidr_block           = var.vpc_cidr
  enable_dns_support   = true
  enable_dns_hostnames = true
  tags                 = { Name = local.prefix }
}

# 새 VPC의 기본 보안 그룹에는 수신·송신 허용 규칙을 두지 않는다.
# 워크로드별 규칙은 통신 대상과 포트가 확정될 때 전용 그룹에 부여한다.
resource "aws_default_security_group" "this" {
  vpc_id  = aws_vpc.this.id
  ingress = []
  egress  = []
  tags    = { Name = "${local.prefix}-default-deny" }
}

resource "aws_subnet" "this" {
  for_each = local.subnets

  vpc_id                  = aws_vpc.this.id
  availability_zone       = each.value.az
  cidr_block              = each.value.cidr
  map_public_ip_on_launch = false
  tags = merge(
    { Name = "${local.prefix}-${each.key}", Tier = each.value.tier },
    each.value.tier == "workload" ? { "kubernetes.io/role/internal-elb" = "1" } : {}
  )
}
