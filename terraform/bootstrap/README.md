# Terraform 상태 저장소 준비

코드 동결과 AWS 사용 승인 후 담당자가 먼저 기존 상태 버킷을 확인한다. 사용 가능한 버킷이 있으면 이를 사용한다. 별도 생성이 필요한 경우에만 버킷 소유자와 삭제·보존 기준을 확정한 뒤 이 경로에 독립 구성을 추가한다. 네트워크 코드로 상태 버킷을 자동 생성하지 않는다.

- 환경별로 계정·자격 증명·버킷을 분리한다. 서울 리전의 버킷에서 공개 접근 차단, 버전 관리, 암호화, 최소 권한과 이전 버전 복원 가능 여부를 확인한다.
- `sandbox`의 키는 `moduta/sandbox/terraform.tfstate`, `demo`의 키는 `moduta/demo/terraform.tfstate`로 고정했다. 두 구성 모두 S3 잠금을 사용한다. [상태 및 잠금 파일 권한](https://developer.hashicorp.com/terraform/language/backend/s3#permissions-required)을 구분한다.
- 승인된 버킷 이름과 대상 계정 목록은 각 환경 전용 로컬 `.tfbackend` 파일의 `bucket`과 `allowed_account_ids`로 전달한다. 실제 자격 증명은 이 파일에 넣지 않는다. 공급자용 `aws_account_id`와 백엔드 계정 제한은 별도로 확인한다.
- 동결 전 로컬 검증은 `init -backend=false`만 사용한다. 버킷과 계정 정보는 필요 없다.
