resource "aws_vpc" "cassian" {
  cidr_block           = "10.42.0.0/16"
  enable_dns_hostnames = true
  enable_dns_support   = true
  tags                 = { Name = "${var.cluster_name}-vpc" }
}
resource "aws_internet_gateway" "cassian" {
  vpc_id = aws_vpc.cassian.id
}
resource "aws_subnet" "workers" {
  for_each                = { for index, zone in var.availability_zones : zone => index }
  vpc_id                  = aws_vpc.cassian.id
  availability_zone       = each.key
  cidr_block              = cidrsubnet(aws_vpc.cassian.cidr_block, 8, each.value)
  map_public_ip_on_launch = true
  tags                    = { Name = "${var.cluster_name}-${each.key}", "kubernetes.io/role/elb" = "1" }
}
resource "aws_route_table" "public" {
  vpc_id = aws_vpc.cassian.id
}
resource "aws_route" "internet" {
  route_table_id         = aws_route_table.public.id
  destination_cidr_block = "0.0.0.0/0"
  gateway_id             = aws_internet_gateway.cassian.id
}
resource "aws_route_table_association" "workers" {
  for_each       = aws_subnet.workers
  subnet_id      = each.value.id
  route_table_id = aws_route_table.public.id
}
