# sandbox는 로컬 검증 전용이다. init -backend=false로 검사하고 실제 버킷에 연결하지 않는다.
terraform {
  # 환경별 리전·키 분리를 유지한다. 이 블록 자체가 원격 상태 접근을 차단하지는 않는다.
  backend "s3" {
    key          = "moduta/sandbox/terraform.tfstate"
    region       = "ap-southeast-2"
    encrypt      = true
    use_lockfile = true
  }
}
