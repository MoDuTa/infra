output "approved_services_by_repository" {
  description = "서비스 담당자와 인프라 담당자가 별도 코드 리뷰로 승인한 GitHub 저장소별 ECR 서비스 키"
  # 요청이나 ECR 목록에서 생성하지 않는다. 실제 발행 권한은 별도 요청이 있어야 구성한다.
  value = {
    "MoDuTa/backend" = [
      # 중앙 12종
      "account", "billing", "gateway", "mileage", "notification", "payment",
      "policy", "rental-central", "settlement", "simulator", "statistics", "tenant",
      # 지역 7종. 서울과 대전은 같은 이미지를 사용한다.
      "bike", "field-ops", "integration", "prediction", "rental-regional", "report", "station",
    ]
    "MoDuTa/admin-web" = ["admin-web"]
  }
}
