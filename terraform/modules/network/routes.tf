resource "aws_internet_gateway" "this" {
  vpc_id = aws_vpc.this.id
  tags   = { Name = "${local.prefix}-igw" }
}

# 데이터 전용 라우팅 테이블에는 VPC 내부 경로만 남긴다.
resource "aws_route_table" "this" {
  for_each = local.tiers
  vpc_id   = aws_vpc.this.id
  tags     = { Name = "${local.prefix}-${each.key}" }
}

resource "aws_route_table_association" "this" {
  for_each       = local.subnets
  subnet_id      = aws_subnet.this[each.key].id
  route_table_id = aws_route_table.this[each.value.tier].id
}

resource "aws_route" "public" {
  route_table_id         = aws_route_table.this["public"].id
  destination_cidr_block = "0.0.0.0/0"
  gateway_id             = aws_internet_gateway.this.id
}

resource "aws_eip" "nat" {
  count  = var.enable_nat ? 1 : 0
  domain = "vpc"
  tags   = { Name = "${local.prefix}-nat" }
}

# 51시간 시험 견적에 맞춰 두 AZ가 하나를 공유한다. 첫 AZ 장애 시 양쪽의 외부 통신이 중단될 수 있다.
resource "aws_nat_gateway" "this" {
  count         = var.enable_nat ? 1 : 0
  allocation_id = aws_eip.nat[0].id
  subnet_id     = aws_subnet.this["public-0"].id
  tags          = { Name = "${local.prefix}-nat" }
  depends_on    = [aws_route.public, aws_route_table_association.this]
}

resource "aws_route" "workload" {
  count                  = var.enable_nat ? 1 : 0
  route_table_id         = aws_route_table.this["workload"].id
  destination_cidr_block = "0.0.0.0/0"
  nat_gateway_id         = aws_nat_gateway.this[0].id
}
