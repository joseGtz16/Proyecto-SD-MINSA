variable "create_mobile_nat" {
  type    = bool
  default = false
}
data "aws_vpc" "default" {
  default = true
}
data "aws_subnets" "public" {
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.default.id]
  }
  filter {
    name   = "default-for-az"
    values = ["true"]
  }
}
data "aws_subnet" "public" {
  id = sort(data.aws_subnets.public.ids)[0]
}
resource "aws_subnet" "mobile" {
  count             = var.create_mobile_nat ? 1 : 0
  vpc_id            = data.aws_vpc.default.id
  cidr_block        = cidrsubnet(data.aws_vpc.default.cidr_block, 8, 240)
  availability_zone = data.aws_subnet.public.availability_zone
  tags              = { Name = "minsa-mobile-private" }
}
resource "aws_eip" "nat" {
  count  = length(aws_subnet.mobile)
  domain = "vpc"
}
resource "aws_nat_gateway" "mobile" {
  count         = length(aws_subnet.mobile)
  allocation_id = aws_eip.nat[0].id
  subnet_id     = data.aws_subnet.public.id
  tags          = { Name = "minsa-mobile" }
}
resource "aws_route_table" "mobile" {
  count  = length(aws_subnet.mobile)
  vpc_id = data.aws_vpc.default.id
  route {
    cidr_block     = "0.0.0.0/0"
    nat_gateway_id = aws_nat_gateway.mobile[0].id
  }
}
resource "aws_route_table_association" "mobile" {
  count          = length(aws_subnet.mobile)
  subnet_id      = aws_subnet.mobile[0].id
  route_table_id = aws_route_table.mobile[0].id
}
