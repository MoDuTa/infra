terraform {
  required_version = ">= 1.10.0, < 2.0.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.25.0"
    }
  }
}

locals {
  environment = "demo"
  aws_region  = "ap-northeast-2"
}

provider "aws" {
  region              = local.aws_region
  allowed_account_ids = [var.aws_account_id]

  default_tags {
    tags = {
      Project     = "MoDuTa"
      Environment = local.environment
      ManagedBy   = "Terraform"
    }
  }
}

module "network" {
  source             = "../../modules/network"
  environment        = local.environment
  aws_region         = local.aws_region
  vpc_cidr           = var.vpc_cidr
  availability_zones = var.availability_zones
  enable_nat         = true
}

module "iam" {
  source = "../../modules/iam"
  count  = var.eks == null ? 0 : 1

  environment        = local.environment
  aws_region         = local.aws_region
  aws_account_id     = var.aws_account_id
  create_roles       = var.eks.create_roles
  existing_role_arns = var.eks.existing_role_arns
}

module "eks" {
  source = "../../modules/eks"
  count  = var.eks == null ? 0 : 1

  environment                = local.environment
  aws_account_id             = var.aws_account_id
  vpc_id                     = module.network.vpc_id
  vpc_cidr                   = var.vpc_cidr
  service_ipv4_cidr          = var.eks.service_ipv4_cidr
  workload_subnet_ids        = module.network.workload_subnet_ids
  data_subnet_ids            = module.network.data_subnet_ids
  role_arns                  = module.iam[0].role_arns
  admin_role_arn             = var.eks.admin_role_arn
  operator_security_group_id = var.eks.operator_security_group_id
  kubernetes_version         = var.eks.kubernetes_version
  addon_versions             = var.eks.addon_versions
  node_group_scaling         = var.eks.node_group_scaling
  data_access_node_groups    = keys(var.node_data_access)
  enable_alb_targets         = var.alb_controller != null
}

module "alb_controller" {
  source = "../../modules/alb-controller"
  count  = var.alb_controller != null && var.eks != null ? 1 : 0

  aws_account_id           = var.aws_account_id
  vpc_id                   = module.network.vpc_id
  workload_subnet_ids      = module.network.workload_subnet_ids
  cluster_name             = module.eks[0].cluster_name
  target_security_group_id = module.eks[0].alb_target_security_group_id
  create_role              = var.alb_controller.create_role
  existing_role_arn        = var.alb_controller.existing_role_arn
}

module "ecr" {
  source = "../../modules/ecr"
  count  = var.ecr == null ? 0 : 1

  environment          = local.environment
  services             = var.ecr.services
  untagged_expiry_days = var.ecr.untagged_expiry_days
}

module "github_ecr_approvals" {
  source = "./github-ecr-approvals"
}

module "github_ecr_publisher" {
  source = "../../modules/github-oidc-ecr"
  count  = var.github_ecr_publisher != null && var.ecr != null ? 1 : 0

  aws_account_id                  = var.aws_account_id
  create_provider                 = try(var.github_ecr_publisher.create_provider, false)
  existing_provider_arn           = try(var.github_ecr_publisher.existing_provider_arn, null)
  approved_services_by_repository = module.github_ecr_approvals.approved_services_by_repository
  services_by_repository          = var.github_ecr_publisher.services_by_repository
  repository_arns                 = { for key, repo in module.ecr[0].repositories : key => repo.arn }

  reserved_role_arns = concat(
    var.eks == null ? [] : [var.eks.admin_role_arn],
    try(values(var.eks.existing_role_arns), []),
    try(var.alb_controller.existing_role_arn, null) == null ? [] : [var.alb_controller.existing_role_arn],
  )
}

module "s3" {
  source = "../../modules/s3"
  count  = var.model_s3 == null ? 0 : 1

  environment                            = local.environment
  bucket_suffix                          = var.model_s3.bucket_suffix
  model_prefixes                         = var.model_s3.model_prefixes
  abort_incomplete_multipart_upload_days = var.model_s3.abort_incomplete_multipart_upload_days
}

locals {
  # EKS가 없는 환경에서는 금지할 클러스터 SG가 없다.
  eks_cluster_security_group_id = one(module.eks[*].cluster_security_group_id)
}

module "node_access" {
  source = "../../modules/node-access"

  eks_enabled             = var.eks != null
  node_data_access        = var.node_data_access
  node_security_group_ids = var.eks == null || length(var.node_data_access) == 0 ? {} : module.eks[0].node_security_group_ids
  service_clients = {
    rds   = var.rds == null ? null : var.rds.client_security_group_ids
    redis = var.redis == null ? null : var.redis.client_security_group_ids
    kafka = var.kafka == null ? null : var.kafka.client_security_group_ids
  }
}

module "rds" {
  source = "../../modules/rds"
  count  = var.rds == null ? 0 : 1

  environment                   = local.environment
  vpc_id                        = module.network.vpc_id
  data_subnet_ids               = module.network.data_subnet_ids
  eks_cluster_security_group_id = local.eks_cluster_security_group_id
  client_security_group_ids     = module.node_access.client_security_group_ids.rds
  engine_version                = var.rds.engine_version
  instance_class                = var.rds.instance_class
  allocated_storage             = var.rds.allocated_storage
  backup_retention_period       = var.rds.backup_retention_period
  maintenance_window            = var.rds.maintenance_window
  deletion_protection           = var.rds.deletion_protection
  snapshot_generation           = var.rds.snapshot_generation
}

module "redis" {
  source = "../../modules/redis"
  count  = var.redis == null ? 0 : 1

  environment                   = local.environment
  vpc_id                        = module.network.vpc_id
  data_subnet_ids               = module.network.data_subnet_ids
  eks_cluster_security_group_id = local.eks_cluster_security_group_id
  client_security_group_ids     = module.node_access.client_security_group_ids.redis
  engine_version                = var.redis.engine_version
  node_type                     = var.redis.node_type
  user_group_id                 = var.redis.user_group_id
}

module "kafka" {
  source = "../../modules/kafka"
  count  = var.kafka == null ? 0 : 1

  environment                   = local.environment
  vpc_id                        = module.network.vpc_id
  subnet_id                     = module.network.workload_subnet_ids[0]
  eks_cluster_security_group_id = local.eks_cluster_security_group_id
  client_security_group_ids     = module.node_access.client_security_group_ids.kafka
  ami_id                        = var.kafka.ami_id
  instance_type                 = var.kafka.instance_type
  volume_size                   = var.kafka.volume_size
  client_port                   = var.kafka.client_port
}
