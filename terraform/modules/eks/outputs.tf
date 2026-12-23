output "cluster_name" {
  description = "환경별 공유 EKS 클러스터 이름"
  value       = aws_eks_cluster.this.name
}

output "cluster_endpoint" {
  description = "승인된 사설 경로에서 사용할 Kubernetes API 주소"
  value       = aws_eks_cluster.this.endpoint
}

output "cluster_security_group_id" {
  description = "제어 영역과 워커가 공유하는 EKS 관리 보안 그룹 ID"
  value       = aws_eks_cluster.this.vpc_config[0].cluster_security_group_id
}

output "alb_target_security_group_id" {
  description = "중앙 워커에 연결한 내부 ALB 대상 SG ID. 비활성 시 null"
  value       = one(aws_security_group.alb_target[*].id)
}

output "node_security_group_ids" {
  description = "데이터 접근용 출발지 SG를 연결한 노드 그룹별 전용 SG ID"
  value       = { for role, sg in aws_security_group.node_data : role => sg.id }
}

output "node_groups" {
  description = "역할별 노드 그룹 이름, 인스턴스 유형, 용량 범위와 Kubernetes 라벨"
  value = { for name, group in aws_eks_node_group.this : name => {
    name          = group.node_group_name
    instance_type = aws_launch_template.this[name].instance_type
    min_size      = group.scaling_config[0].min_size
    desired_size  = group.scaling_config[0].desired_size
    max_size      = group.scaling_config[0].max_size
    labels        = group.labels
  } }
}

output "addon_versions" {
  description = "EKS 관리형 애드온별 적용 버전"
  value = { for addon in [
    aws_eks_addon.agent, aws_eks_addon.cni, aws_eks_addon.proxy, aws_eks_addon.dns
  ] : addon.addon_name => addon.addon_version }
}
