mock_provider "aws" {}

variables {
  environment     = "demo"
  vpc_id          = "vpc-00000001"
  data_subnet_ids = ["subnet-00000001", "subnet-00000002"]
  engine_version  = "7.1"
  node_type       = "cache.t4g.micro"
  user_group_id   = "demo-sessions"
}

run "reject_cluster_security_group_by_id" {
  command = plan
  variables {
    eks_cluster_security_group_id = "sg-00000099"
    client_security_group_ids     = { approved = "sg-00000002", disguised = "sg-00000099" }
  }
  expect_failures = [aws_vpc_security_group_ingress_rule.client["disguised"]]
}
