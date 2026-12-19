# 승인 후 별도 .tfbackend 파일로 환경 전용 bucket과 allowed_account_ids를 전달한다.
terraform {
  # 백엔드는 공급자와 독립적이며 아래 리전은 이 환경의 신규 상태 버킷 위치다.
  backend "s3" {
    key          = "moduta/sandbox/terraform.tfstate"
    region       = "ap-southeast-2"
    encrypt      = true
    use_lockfile = true
  }
}
