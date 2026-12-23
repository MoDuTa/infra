output "approved_services_by_repository" {
  description = "서비스 담당자와 인프라 담당자가 별도 코드 리뷰로 승인한 GitHub 저장소별 ECR 서비스 키"
  # 요청이나 ECR 목록에서 자동으로 채우지 않는다. 운영 승인이 없으면 빈 상태로 둔다.
  value = {}
}
