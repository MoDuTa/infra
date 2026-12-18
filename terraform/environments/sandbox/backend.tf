# 승인 후 별도 .tfbackend 파일로 환경 전용 bucket과 allowed_account_ids를 전달한다.
terraform {
  backend "s3" {
    key          = "moduta/sandbox/terraform.tfstate"
    region       = "ap-northeast-2"
    encrypt      = true
    use_lockfile = true
  }
}
