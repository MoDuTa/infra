resource "aws_internet_gateway" "this" {
  vpc_id = aws_vpc.this.id
  tags   = { Name = "${local.prefix}-igw" }
}

# 데이터 전용 라우팅 테이블에는 VPC 내부 경로만 남긴다.
resource "aws_route_table" "this" {
  for_each = toset([for subnet in local.subnets : subnet.route_table])
  vpc_id   = aws_vpc.this.id
  tags     = { Name = "${local.prefix}-${each.key}" }
}

resource "aws_route_table_association" "this" {
  for_each       = local.subnets
  subnet_id      = aws_subnet.this[each.key].id
  route_table_id = aws_route_table.this[each.value.route_table].id

  # workload-1을 전환하기 전에 새 테이블의 인터넷 및 S3 경로를 준비한다.
  depends_on = [aws_route.public, aws_route.workload, aws_vpc_endpoint.s3]
}

resource "aws_route" "public" {
  route_table_id         = aws_route_table.this["public"].id
  destination_cidr_block = "0.0.0.0/0"
  gateway_id             = aws_internet_gateway.this.id
}

resource "aws_eip" "nat" {
  count  = var.enable_nat ? length(var.availability_zones) : 0
  domain = "vpc"
  tags   = { Name = count.index == 0 ? "${local.prefix}-nat" : "${local.prefix}-nat-${count.index}" }
}

# IGW 경로만 선행시켜 서브넷 연결과의 순환 의존성을 피한다.
resource "aws_nat_gateway" "this" {
  count         = length(aws_eip.nat)
  allocation_id = aws_eip.nat[count.index].id
  subnet_id     = aws_subnet.this["public-${count.index}"].id
  tags          = aws_eip.nat[count.index].tags
  depends_on    = [aws_route.public]
}

resource "aws_route" "workload" {
  count                  = length(aws_nat_gateway.this)
  route_table_id         = aws_route_table.this[local.workload_table_keys[count.index]].id
  destination_cidr_block = "0.0.0.0/0"
  nat_gateway_id         = aws_nat_gateway.this[count.index].id
}

# 두 워크로드 테이블에만 연결한다. 실제 S3 prefix list 경로는 AWS가 관리한다.
resource "aws_vpc_endpoint" "s3" {
  count             = var.enable_nat ? 1 : 0
  vpc_id            = aws_vpc.this.id
  service_name      = "com.amazonaws.${var.aws_region}.s3"
  vpc_endpoint_type = "Gateway"
  route_table_ids   = aws_route.workload[*].route_table_id
  tags              = { Name = "${local.prefix}-s3" }
}
