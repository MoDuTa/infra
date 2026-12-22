mock_provider "aws" {
  mock_resource "aws_iam_role" {
    defaults = { arn = "arn:aws:iam::000000000000:role/moduta-demo-alb-controller" }
  }
  mock_resource "aws_security_group" {
    defaults = { id = "sg-00000002" }
  }
}

variables {
  aws_account_id           = "000000000000"
  cluster_name             = "moduta-demo"
  vpc_id                   = "vpc-00000001"
  workload_subnet_ids      = ["subnet-00000002", "subnet-00000001"]
  target_security_group_id = "sg-00000001"
  create_role              = true
}

run "dedicated_pod_identity" {
  command = plan

  assert {
    condition = (
      aws_iam_role.controller[0].name == "moduta-demo-alb-controller" &&
      aws_iam_role_policy.controller[0].role == aws_iam_role.controller[0].name &&
      one(jsondecode(aws_iam_role.controller[0].assume_role_policy).Statement) == {
        Effect    = "Allow"
        Principal = { Service = "pods.eks.amazonaws.com" }
        Action    = ["sts:AssumeRole", "sts:TagSession"]
        Condition = {
          StringEquals = {
            "aws:RequestTag/eks-cluster-arn"            = "arn:aws:eks:ap-northeast-2:000000000000:cluster/moduta-demo"
            "aws:RequestTag/kubernetes-namespace"       = "kube-system"
            "aws:RequestTag/kubernetes-service-account" = "aws-load-balancer-controller"
          }
        }
      }
    )
    error_message = "서울 demo의 전용 ServiceAccount만 역할을 사용할 수 있어야 합니다."
  }

  assert {
    condition = (
      aws_eks_pod_identity_association.controller.cluster_name == var.cluster_name &&
      aws_eks_pod_identity_association.controller.namespace == "kube-system" &&
      aws_eks_pod_identity_association.controller.service_account == "aws-load-balancer-controller" &&
      toset(keys(aws_vpc_security_group_ingress_rule.target)) == toset(["gateway", "admin_web"])
    )
    error_message = "Controller의 연결 대상과 SG 식별자 확정 전 규칙 키를 확인하세요."
  }
}

run "owned_internal_alb_only" {
  command = apply

  assert {
    condition = (
      output.role_arn == aws_iam_role.controller[0].arn &&
      output.role_arn == aws_eks_pod_identity_association.controller.role_arn &&
      length(aws_iam_role_policy.controller[0].policy) <= 10240
    )
    error_message = "생성한 전용 역할로 연결하고 인라인 정책 길이 제한을 지켜야 합니다."
  }

  assert {
    condition = alltrue([for st in jsondecode(aws_iam_role_policy.controller[0].policy).Statement :
      st.Effect == "Allow" && (
        st.Sid == "DiscoverInSeoul" ? (
          st.Resource == "*" && st.Condition.StringEquals == { "aws:RequestedRegion" = "ap-northeast-2" } &&
          alltrue([for action in st.Action : can(regex("^(ec2|elasticloadbalancing):Describe[A-Za-z]+$", action))])
          ) : st.Sid == "CreateElbServiceRole" ? (
          st.Action == ["iam:CreateServiceLinkedRole"] &&
          st.Resource == "arn:aws:iam::000000000000:role/aws-service-role/elasticloadbalancing.amazonaws.com/AWSServiceRoleForElasticLoadBalancing" &&
          st.Condition.StringEquals == { "iam:AWSServiceName" = "elasticloadbalancing.amazonaws.com" }
          ) : (
          alltrue([for arn in flatten([st.Resource]) :
            can(regex("^arn:aws:elasticloadbalancing:ap-northeast-2:000000000000:((loadbalancer|listener|listener-rule)/app|targetgroup)/", arn))
          ]) &&
          alltrue([for action in st.Action : can(regex("^elasticloadbalancing:[A-Za-z]+$", action))]) &&
          alltrue([for prefix in startswith(st.Sid, "Create") || st.Sid == "TagOnCreate" ? ["RequestTag"] : ["ResourceTag"] :
            st.Condition.StringEquals["aws:${prefix}/elbv2.k8s.aws/cluster"] == "moduta-demo" &&
            st.Condition.StringEquals["aws:${prefix}/ingress.k8s.aws/stack"] == "moduta-demo"
          ])
        )
      )
    ])
    error_message = "조회만 서울 리전의 전체 리소스에 허용합니다. 변경 권한은 전용 ELB 서비스 역할과 소유 태그가 일치하는 ALB 계열 리소스로 한정하세요."
  }

  assert {
    condition = toset(flatten([for st in jsondecode(aws_iam_role_policy.controller[0].policy).Statement : st.Action])) == toset([
      "iam:CreateServiceLinkedRole",
      "ec2:DescribeAvailabilityZones", "ec2:DescribeInstances", "ec2:DescribeNetworkInterfaces", "ec2:DescribeRouteTables",
      "ec2:DescribeSecurityGroups", "ec2:DescribeSubnets", "ec2:DescribeVpcs",
      "elasticloadbalancing:DescribeListenerAttributes", "elasticloadbalancing:DescribeListeners",
      "elasticloadbalancing:DescribeLoadBalancerAttributes", "elasticloadbalancing:DescribeLoadBalancers",
      "elasticloadbalancing:DescribeRules", "elasticloadbalancing:DescribeTags", "elasticloadbalancing:DescribeTargetGroupAttributes",
      "elasticloadbalancing:DescribeTargetGroups", "elasticloadbalancing:DescribeTargetHealth",
      "elasticloadbalancing:CreateLoadBalancer", "elasticloadbalancing:SetSecurityGroups", "elasticloadbalancing:SetSubnets",
      "elasticloadbalancing:CreateListener", "elasticloadbalancing:CreateRule", "elasticloadbalancing:CreateTargetGroup",
      "elasticloadbalancing:AddTags", "elasticloadbalancing:RemoveTags", "elasticloadbalancing:ModifyLoadBalancerAttributes",
      "elasticloadbalancing:SetIpAddressType", "elasticloadbalancing:DeleteLoadBalancer",
      "elasticloadbalancing:ModifyListenerAttributes", "elasticloadbalancing:DeleteListener",
      "elasticloadbalancing:ModifyRule", "elasticloadbalancing:SetRulePriorities", "elasticloadbalancing:DeleteRule",
      "elasticloadbalancing:ModifyTargetGroup", "elasticloadbalancing:ModifyTargetGroupAttributes",
      "elasticloadbalancing:DeleteTargetGroup", "elasticloadbalancing:RegisterTargets", "elasticloadbalancing:DeregisterTargets",
      "elasticloadbalancing:ModifyListener"
    ])
    error_message = "검토한 API 목록을 유지하세요. SG 변경, WAF, Shield, 인증서, NLB 비밀키 등의 권한은 부여하지 않습니다."
  }

  assert {
    condition = one([for st in jsondecode(aws_iam_role_policy.controller[0].policy).Statement :
      st.Condition if contains(st.Action, "elasticloadbalancing:CreateLoadBalancer")
      ]) == {
      StringEquals = {
        "aws:RequestTag/elbv2.k8s.aws/cluster" = "moduta-demo"
        "aws:RequestTag/ingress.k8s.aws/stack" = "moduta-demo"
        "elasticloadbalancing:Scheme"          = "internal"
      }
      Null = {
        "elasticloadbalancing:SecurityGroup" = "false"
        "elasticloadbalancing:Subnet"        = "false"
      }
      "ForAllValues:StringEqualsIgnoreCase" = {
        "elasticloadbalancing:SecurityGroup" = [output.security_group_id]
        "elasticloadbalancing:Subnet"        = var.workload_subnet_ids
      }
    }
    error_message = "ALB 생성은 internal, 지정한 SG, 두 워크로드 서브넷, 승인된 클러스터와 IngressGroup 태그로 제한해야 합니다."
  }

  assert {
    condition = alltrue([for key, binding in {
      SecurityGroup = { action = "SetSecurityGroups", ids = [output.security_group_id] }
      Subnet        = { action = "SetSubnets", ids = var.workload_subnet_ids }
      } : one([for st in jsondecode(aws_iam_role_policy.controller[0].policy).Statement :
        st.Condition.Null["elasticloadbalancing:${key}"] == "false" &&
        st.Condition["ForAllValues:StringEqualsIgnoreCase"]["elasticloadbalancing:${key}"] == binding.ids
        if contains(st.Action, "elasticloadbalancing:${binding.action}")
      ])
    ])
    error_message = "기존 ALB의 SG·서브넷을 바꿀 때도 생성 시점과 동일한 제한을 유지하세요."
  }
}

run "private_targets_and_health_checks" {
  command = apply

  assert {
    condition = (
      aws_security_group.frontend.vpc_id == var.vpc_id &&
      output.security_group_id == aws_security_group.frontend.id &&
      length(aws_security_group.frontend.ingress) == 0 &&
      length(aws_security_group.frontend.egress) == 2 &&
      toset(aws_security_group.frontend.egress[*].from_port) == toset([8080, 3000]) &&
      alltrue([for rule in aws_security_group.frontend.egress :
        rule.protocol == "tcp" && rule.from_port == rule.to_port &&
        rule.security_groups == toset([var.target_security_group_id]) &&
        rule.self == null && rule.cidr_blocks == null && rule.ipv6_cidr_blocks == null && rule.prefix_list_ids == null
      ])
    )
    error_message = "ALB 전용 SG는 수신을 차단하고 central의 TCP 8080과 3000으로만 송신해야 합니다."
  }

  assert {
    condition = alltrue([for key, port in { gateway = 8080, admin_web = 3000 } :
      aws_vpc_security_group_ingress_rule.target[key].security_group_id == var.target_security_group_id &&
      aws_vpc_security_group_ingress_rule.target[key].referenced_security_group_id == output.security_group_id &&
      aws_vpc_security_group_ingress_rule.target[key].ip_protocol == "tcp" &&
      aws_vpc_security_group_ingress_rule.target[key].from_port == port &&
      aws_vpc_security_group_ingress_rule.target[key].to_port == port &&
      aws_vpc_security_group_ingress_rule.target[key].cidr_ipv4 == null &&
      aws_vpc_security_group_ingress_rule.target[key].cidr_ipv6 == null &&
      aws_vpc_security_group_ingress_rule.target[key].prefix_list_id == null
    ])
    error_message = "central 대상 규칙은 ALB SG에서 오는 각 애플리케이션과 상태 확인 트래픽만 허용해야 합니다."
  }
}

run "reuse_without_iam_mutation" {
  command = plan
  variables {
    create_role       = false
    existing_role_arn = "arn:aws:iam::000000000000:role/approved/controller"
  }

  assert {
    condition = (
      length(aws_iam_role.controller) == 0 && length(aws_iam_role_policy.controller) == 0 &&
      aws_eks_pod_identity_association.controller.role_arn == var.existing_role_arn && output.role_arn == var.existing_role_arn
    )
    error_message = "역할 재사용 시 IAM을 변경하지 않고 이미 승인된 전용 역할을 연결하세요."
  }
}

run "reject_mixed_modes" {
  command = plan
  variables {
    existing_role_arn = "arn:aws:iam::000000000000:role/approved/controller"
  }
  expect_failures = [var.existing_role_arn]
}

run "reject_reuse_without_arn" {
  command = plan
  variables {
    create_role       = false
    existing_role_arn = null
  }
  expect_failures = [var.existing_role_arn]
}

run "reject_foreign_role" {
  command = plan
  variables {
    create_role       = false
    existing_role_arn = "arn:aws:iam::111111111111:role/controller"
  }
  expect_failures = [var.existing_role_arn]
}

run "reject_malformed_role" {
  command = plan
  variables {
    create_role       = false
    existing_role_arn = "arn:aws:iam::000000000000:role/approved/*"
  }
  expect_failures = [var.existing_role_arn]
}

run "reject_service_linked_role" {
  command = plan
  variables {
    create_role       = false
    existing_role_arn = "arn:aws:iam::000000000000:role/aws-service-role/elasticloadbalancing.amazonaws.com/AWSServiceRoleForElasticLoadBalancing"
  }
  expect_failures = [var.existing_role_arn]
}

run "reject_sandbox_cluster" {
  command = plan
  variables {
    cluster_name = "moduta-sandbox"
  }
  expect_failures = [var.cluster_name]
}

run "reject_invalid_target_sg" {
  command = plan
  variables {
    target_security_group_id = "sg-not-approved"
  }
  expect_failures = [var.target_security_group_id]
}

run "reject_repeated_workload_subnet" {
  command = plan
  variables {
    workload_subnet_ids = ["subnet-00000001", "subnet-00000001"]
  }
  expect_failures = [var.workload_subnet_ids]
}

run "reject_null_workload_subnet" {
  command = plan
  variables {
    workload_subnet_ids = ["subnet-00000001", null]
  }
  expect_failures = [var.workload_subnet_ids]
}
