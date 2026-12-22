# v3.8.0 공식 정책 중 HTTP Ingress에 필요한 작업만 허용한다. 출처와 제외 항목은 README 참조.
locals {
  elb_prefix   = "arn:aws:elasticloadbalancing:${local.region}:${var.aws_account_id}"
  alb_arn      = "${local.elb_prefix}:loadbalancer/app/*/*"
  listener_arn = "${local.elb_prefix}:listener/app/*/*/*"
  rule_arn     = "${local.elb_prefix}:listener-rule/app/*/*/*/*"
  target_arn   = "${local.elb_prefix}:targetgroup/*/*"
  resources    = [local.alb_arn, local.listener_arn, local.rule_arn, local.target_arn]

  # Controller가 생성하는 IngressGroup 소유 태그 두 개를 생성 시점과 이후 변경 시점에 각각 대조한다.
  owner_tags = {
    "elbv2.k8s.aws/cluster" = var.cluster_name
    "ingress.k8s.aws/stack" = "moduta-demo"
  }
  request_tags  = { for k, v in local.owner_tags : "aws:RequestTag/${k}" => v }
  resource_tags = { for k, v in local.owner_tags : "aws:ResourceTag/${k}" => v }

  allowed_sg      = { "elasticloadbalancing:SecurityGroup" = [aws_security_group.frontend.id] }
  allowed_subnets = { "elasticloadbalancing:Subnet" = var.workload_subnet_ids }
}

resource "aws_iam_role_policy" "controller" {
  count = var.create_role ? 1 : 0
  name  = "internal-alb"
  role  = aws_iam_role.controller[0].name

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "CreateElbServiceRole"
        Effect   = "Allow"
        Action   = ["iam:CreateServiceLinkedRole"]
        Resource = "arn:aws:iam::${var.aws_account_id}:role/aws-service-role/elasticloadbalancing.amazonaws.com/AWSServiceRoleForElasticLoadBalancing"
        Condition = {
          StringEquals = { "iam:AWSServiceName" = "elasticloadbalancing.amazonaws.com" }
        }
      },
      {
        Sid    = "DiscoverInSeoul"
        Effect = "Allow"
        Action = [
          "ec2:DescribeAvailabilityZones",
          "ec2:DescribeInstances",
          "ec2:DescribeNetworkInterfaces",
          "ec2:DescribeRouteTables",
          "ec2:DescribeSecurityGroups",
          "ec2:DescribeSubnets",
          "ec2:DescribeVpcs",
          "elasticloadbalancing:DescribeListenerAttributes",
          "elasticloadbalancing:DescribeListeners",
          "elasticloadbalancing:DescribeLoadBalancerAttributes",
          "elasticloadbalancing:DescribeLoadBalancers",
          "elasticloadbalancing:DescribeRules",
          "elasticloadbalancing:DescribeTags",
          "elasticloadbalancing:DescribeTargetGroupAttributes",
          "elasticloadbalancing:DescribeTargetGroups",
          "elasticloadbalancing:DescribeTargetHealth",
        ]
        Resource  = "*"
        Condition = { StringEquals = { "aws:RequestedRegion" = local.region } }
      },
      {
        Sid      = "CreateInternalAlb"
        Effect   = "Allow"
        Action   = ["elasticloadbalancing:CreateLoadBalancer"]
        Resource = local.alb_arn
        Condition = {
          StringEquals = merge(local.request_tags, { "elasticloadbalancing:Scheme" = "internal" })
          # ForAllValues는 키가 없을 때도 참이므로 두 요청 필드를 필수로 둔다.
          Null = {
            "elasticloadbalancing:SecurityGroup" = "false"
            "elasticloadbalancing:Subnet"        = "false"
          }
          "ForAllValues:StringEqualsIgnoreCase" = merge(local.allowed_sg, local.allowed_subnets)
        }
      },
      {
        Sid      = "OnlyFrontendGroup"
        Effect   = "Allow"
        Action   = ["elasticloadbalancing:SetSecurityGroups"]
        Resource = local.alb_arn
        Condition = {
          StringEquals                          = local.resource_tags
          Null                                  = { "elasticloadbalancing:SecurityGroup" = "false" }
          "ForAllValues:StringEqualsIgnoreCase" = local.allowed_sg
        }
      },
      {
        Sid      = "OnlyWorkloadSubnets"
        Effect   = "Allow"
        Action   = ["elasticloadbalancing:SetSubnets"]
        Resource = local.alb_arn
        Condition = {
          StringEquals                          = local.resource_tags
          Null                                  = { "elasticloadbalancing:Subnet" = "false" }
          "ForAllValues:StringEqualsIgnoreCase" = local.allowed_subnets
        }
      },
      {
        Sid      = "CreateHttpListener"
        Effect   = "Allow"
        Action   = ["elasticloadbalancing:CreateListener"]
        Resource = local.alb_arn
        Condition = {
          StringEquals                = merge(local.request_tags, local.resource_tags)
          Null                        = { "elasticloadbalancing:ListenerProtocol" = "false" }
          "ForAllValues:StringEquals" = { "elasticloadbalancing:ListenerProtocol" = ["HTTP"] }
        }
      },
      {
        Sid      = "CreateIngressRule"
        Effect   = "Allow"
        Action   = ["elasticloadbalancing:CreateRule"]
        Resource = local.listener_arn
        Condition = {
          StringEquals = merge(local.request_tags, local.resource_tags)
        }
      },
      {
        Sid       = "CreateTargetGroup"
        Effect    = "Allow"
        Action    = ["elasticloadbalancing:CreateTargetGroup"]
        Resource  = local.target_arn
        Condition = { StringEquals = local.request_tags }
      },
      {
        Sid      = "TagOnCreate"
        Effect   = "Allow"
        Action   = ["elasticloadbalancing:AddTags"]
        Resource = local.resources
        Condition = {
          StringEquals = merge(local.request_tags, {
            "elasticloadbalancing:CreateAction" = ["CreateLoadBalancer", "CreateListener", "CreateRule", "CreateTargetGroup"]
          })
        }
      },
      {
        Sid      = "ReconcileOtherTags"
        Effect   = "Allow"
        Action   = ["elasticloadbalancing:AddTags", "elasticloadbalancing:RemoveTags"]
        Resource = local.resources
        Condition = {
          StringEquals                             = local.resource_tags
          Null                                     = { "aws:TagKeys" = "false" }
          "ForAllValues:StringNotEqualsIgnoreCase" = { "aws:TagKeys" = keys(local.owner_tags) }
        }
      },
      {
        Sid    = "ManageIngress"
        Effect = "Allow"
        Action = [
          "elasticloadbalancing:ModifyLoadBalancerAttributes",
          "elasticloadbalancing:SetIpAddressType",
          "elasticloadbalancing:DeleteLoadBalancer",
          "elasticloadbalancing:ModifyListenerAttributes",
          "elasticloadbalancing:DeleteListener",
          "elasticloadbalancing:ModifyRule",
          "elasticloadbalancing:SetRulePriorities",
          "elasticloadbalancing:DeleteRule",
          "elasticloadbalancing:ModifyTargetGroup",
          "elasticloadbalancing:ModifyTargetGroupAttributes",
          "elasticloadbalancing:DeleteTargetGroup",
          "elasticloadbalancing:RegisterTargets",
          "elasticloadbalancing:DeregisterTargets",
        ]
        Resource  = local.resources
        Condition = { StringEquals = local.resource_tags }
      },
      {
        Sid      = "ModifyHttpListener"
        Effect   = "Allow"
        Action   = ["elasticloadbalancing:ModifyListener"]
        Resource = local.listener_arn
        Condition = {
          # 규칙 변경 시 프로토콜을 생략할 수 있다. 명시하는 경우 HTTP만 허용한다.
          StringEquals                = local.resource_tags
          "ForAllValues:StringEquals" = { "elasticloadbalancing:ListenerProtocol" = ["HTTP"] }
        }
      },
    ]
  })
}
