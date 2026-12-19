mock_provider "aws" {}

variables {
  environment    = "demo"
  aws_region     = "ap-northeast-2"
  aws_account_id = "000000000000"
}

run "separate_roles_and_policies" {
  command = plan

  assert {
    condition = output.managed_role_names == {
      cluster = "moduta-demo-eks-cluster"
      node    = "moduta-demo-eks-node"
      cni     = "moduta-demo-eks-cni"
    }
    error_message = "클러스터, 워커, CNI 역할이 분리되어야 합니다."
  }

  assert {
    condition = alltrue([
      for key, service in {
        cluster = "eks.amazonaws.com"
        node    = "ec2.amazonaws.com"
        cni     = "pods.eks.amazonaws.com"
        } : (
        one(jsondecode(aws_iam_role.this[key].assume_role_policy).Statement).Effect == "Allow" &&
        one(jsondecode(aws_iam_role.this[key].assume_role_policy).Statement).Principal == { Service = service } &&
        toset(one(jsondecode(aws_iam_role.this[key].assume_role_policy).Statement).Action) == toset(key == "cni" ? ["sts:AssumeRole", "sts:TagSession"] : ["sts:AssumeRole"])
      )
    ])
    error_message = "역할별 신뢰 주체와 허용된 STS 작업을 확인하세요."
  }

  assert {
    condition = one(jsondecode(aws_iam_role.this["cni"].assume_role_policy).Statement).Condition.StringEquals == {
      "aws:RequestTag/eks-cluster-arn"            = "arn:aws:eks:ap-northeast-2:000000000000:cluster/moduta-demo"
      "aws:RequestTag/kubernetes-namespace"       = "kube-system"
      "aws:RequestTag/kubernetes-service-account" = "aws-node"
    }
    error_message = "해당 클러스터의 kube-system/aws-node만 CNI 역할을 사용할 수 있어야 합니다."
  }

  assert {
    condition = { for attachment in aws_iam_role_policy_attachment.this : attachment.policy_arn => attachment.role } == {
      "arn:aws:iam::aws:policy/AmazonEKSClusterPolicy"             = "moduta-demo-eks-cluster"
      "arn:aws:iam::aws:policy/AmazonEKSWorkerNodePolicy"          = "moduta-demo-eks-node"
      "arn:aws:iam::aws:policy/AmazonEC2ContainerRegistryPullOnly" = "moduta-demo-eks-node"
      "arn:aws:iam::aws:policy/AmazonEKS_CNI_Policy"               = "moduta-demo-eks-cni"
    }
    error_message = "허용한 정책 네 개만 연결하세요. 관리자 권한이나 ECR 업로드 권한을 추가하지 마세요."
  }
}

run "environment_specific_names" {
  command = plan
  variables {
    environment    = "sandbox"
    aws_region     = "ap-southeast-2"
    aws_account_id = "111111111111"
  }
  assert {
    condition     = alltrue([for key, name in output.managed_role_names : name == "moduta-sandbox-eks-${key}"])
    error_message = "환경별 역할 이름이 충돌하면 안 됩니다."
  }

  assert {
    condition = one(jsondecode(aws_iam_role.this["cni"].assume_role_policy).Statement).Condition.StringEquals == {
      "aws:RequestTag/eks-cluster-arn"            = "arn:aws:eks:ap-southeast-2:111111111111:cluster/moduta-sandbox"
      "aws:RequestTag/kubernetes-namespace"       = "kube-system"
      "aws:RequestTag/kubernetes-service-account" = "aws-node"
    }
    error_message = "sandbox CNI는 시드니의 지정 계정과 클러스터만 허용해야 합니다. demo ARN이나 와일드카드를 허용하지 마세요."
  }
}

run "reuse_existing_roles" {
  command = plan
  variables {
    create_roles = false
    existing_role_arns = {
      cluster = "arn:aws:iam::000000000000:role/bootcamp/cluster"
      node    = "arn:aws:iam::000000000000:role/bootcamp/node"
      cni     = "arn:aws:iam::000000000000:role/bootcamp/cni"
    }
  }
  assert {
    condition = (
      length(aws_iam_role.this) == 0 &&
      length(aws_iam_role_policy_attachment.this) == 0 &&
      length(output.managed_role_names) == 0 &&
      tomap(output.role_arns) == tomap(var.existing_role_arns)
    )
    error_message = "기존 역할을 사용하면 역할이나 정책 연결을 관리하지 않고 ARN만 전달해야 합니다."
  }
}

run "reject_mixed_modes" {
  command = plan
  variables {
    existing_role_arns = {
      cluster = "arn:aws:iam::000000000000:role/cluster"
      node    = "arn:aws:iam::000000000000:role/node"
      cni     = "arn:aws:iam::000000000000:role/cni"
    }
  }
  expect_failures = [var.existing_role_arns]
}

run "reject_missing_roles" {
  command = plan
  variables {
    create_roles = false
  }
  expect_failures = [var.existing_role_arns]
}

run "reject_role_collision" {
  command = plan
  variables {
    create_roles = false
    existing_role_arns = {
      cluster = "arn:aws:iam::000000000000:role/cluster"
      node    = "arn:aws:iam::000000000000:role/node"
      cni     = "arn:aws:iam::000000000000:role/NODE"
    }
  }
  expect_failures = [var.existing_role_arns]
}

run "reject_other_account" {
  command = plan
  variables {
    create_roles = false
    existing_role_arns = {
      cluster = "arn:aws:iam::000000000000:role/cluster"
      node    = "arn:aws:iam::000000000000:role/node"
      cni     = "arn:aws:iam::111111111111:role/cni"
    }
  }
  expect_failures = [var.existing_role_arns]
}

run "reject_non_role" {
  command = plan
  variables {
    create_roles = false
    existing_role_arns = {
      cluster = "arn:aws:iam::000000000000:user/operator"
      node    = "arn:aws:iam::000000000000:role/node"
      cni     = "arn:aws:iam::000000000000:role/cni"
    }
  }
  expect_failures = [var.existing_role_arns]
}

run "reject_demo_trust_in_sydney" {
  command = plan
  variables {
    aws_region = "ap-southeast-2"
  }
  expect_failures = [var.aws_region]
}

run "reject_sandbox_trust_in_seoul" {
  command = plan
  variables {
    environment = "sandbox"
  }
  expect_failures = [var.aws_region]
}
