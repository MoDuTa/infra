# Terraform 상태 저장소 준비

**실제 백엔드 구축은 승인된 교육기관 계정의 demo(서울 `ap-northeast-2`)만 검토한다.** 개인 프리티어 계정은 사용하지 않는다. sandbox는 로컬 정적 검사와 모의 시험 전용이다. 계정 발급, 자격 증명 설정, 버킷 생성이나 원격 상태 초기화를 하지 않는다.

백엔드의 `region`은 실제 S3 버킷의 위치다. [backend 블록](https://developer.hashicorp.com/terraform/language/backend)은 변수나 locals를 참조할 수 없어 공급자와 별개로 명시한다.

코드 동결과 별도로 demo의 AWS 사용 승인을 받은 뒤 담당자가 기존 버킷·상태·관리 중인 자원을 먼저 확인한다. 하나라도 발견하면 신규 초기화를 중단하고 소유자, 리전, 키, 복원 지점과 재사용 또는 이전 필요성을 별도로 검토한다. 설정만 바꿔 상태를 옮기거나 빈 상태로 기존 자원을 다시 만들지 않는다. 별도 생성이 필요한 경우에만 버킷 소유자와 삭제·보존 기준을 확정한 뒤 이 경로에 독립 구성을 추가한다. 네트워크 코드로 상태 버킷을 자동 생성하지 않는다.

- 환경별로 계정·상태 설정을 분리한다. demo 전용 버킷에서 공개 접근 차단, 버전 관리, 암호화, 최소 권한과 이전 버전 복원 가능 여부를 확인한다.
- `sandbox`의 키는 `moduta/sandbox/terraform.tfstate`, `demo`의 키는 `moduta/demo/terraform.tfstate`로 고정했다. 시드니(`ap-southeast-2`) 리전과 sandbox 키는 코드상 분리 검사용으로만 남긴다. 두 구성 모두 `encrypt = true`와 `use_lockfile = true`를 유지한다. [상태 및 잠금 파일 권한](https://developer.hashicorp.com/terraform/language/backend/s3#permissions-required)을 구분한다.
- 승인된 버킷 이름과 대상 계정 목록은 demo 전용 로컬 `.tfbackend` 파일의 `bucket`과 `allowed_account_ids`로 전달한다. 실제 자격 증명은 이 파일에 넣지 않는다. 공급자용 `aws_account_id`와 백엔드 계정 제한은 별도로 확인한다.
- 로컬 검증은 `init -backend=false`만 사용한다. 실제 버킷과 계정 정보는 필요 없다. 부분 백엔드 선언은 배포 차단 장치가 아니므로 sandbox에 demo 설정이나 자격 증명을 전달하지 않는다.
