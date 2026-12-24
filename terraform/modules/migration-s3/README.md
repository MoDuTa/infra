# 지자체 이관 원본 S3

[인프라 #21](https://github.com/MoDuTa/infra/issues/21)에서 만든 demo 전용 모듈입니다. 한 버킷을 여러 지자체가 사용하며, Terraform 상태·AI 모델·AI팀 내보내기 자료는 따로 관리합니다. 현재 sandbox와 demo 환경에는 연결하지 않았습니다.

## 입력 예시

```hcl
module "migration_s3" {
  source        = "../../modules/migration-s3"
  bucket_suffix = "demo2026test"
  tenant_ids    = ["001", "002"]
}
```

- `bucket_suffix`는 영문 소문자·숫자 8~32자입니다. 개인 식별값을 넣지 않습니다. 실제 이름의 전역 중복 여부는 배포 전에 확인합니다.
- `tenant_ids`는 `"001"`부터 `"999"`까지 세 자리 문자열로 지정합니다. 빈 목록, 중복, `"000"`과 하위 경로는 거절합니다.
- `bucket_name`은 예시에서 `moduta-demo-migration-demo2026test`입니다. `bucket_arn`과 `bucket_region`은 공급자가 반환한 값을 사용합니다.
- `tenant_prefixes`는 예시에서 `{ "001" = "001/", "002" = "002/" }`입니다. 게시 작업이 해당 접두사에 자료 종류별 경로를 붙입니다. 빈 폴더용 객체나 원본은 Terraform으로 만들지 않습니다.

## 접근과 파기

공개 접근 차단 네 항목을 켜고 `BucketOwnerEnforced`로 ACL을 비활성화합니다. 기본 암호화는 SSE-S3입니다. 버킷 정책은 버킷과 모든 객체에 대한 비보안 전송을 거부하는 문장 하나만 둡니다. `force_destroy = false`이므로 버킷을 없애기 전에 남은 자료를 별도로 확인해야 합니다.

접두사는 객체 위치를 구분합니다. 목록에서 지자체를 빼도 파일은 삭제되지 않고 접근 권한도 회수되지 않습니다. 실제 격리에는 별도 IAM 설정이 필요합니다. 지자체 경로 전체를 지역 서비스에 허용하면 Account 전용 원문과 Simulator 키까지 노출됩니다.

[백엔드 #92](https://github.com/MoDuTa/backend/issues/92)에서 자료별 하위 경로, 완료 목록 재통지, 조회 권한과 파기 기한을 협의합니다. 이 모듈은 접근 권한을 부여하지 않으며 버전 관리와 자동 파기 정책을 설정하지 않습니다. 실자료 게시 전 담당자별 권한과 삭제 절차를 확인해야 합니다.

## 로컬 검사

저장소 루트에서 `./scripts/check-terraform.sh`를 실행합니다. [공통 검사 안내](../../README.md#로컬-검사)에 따라 demo 잠금 파일의 AWS Provider 6.25.0을 사용합니다. `--no-provider` 옵션은 이 모듈을 건너뜁니다.

[모의 테스트](tests/migration-s3.tftest.hcl)는 지자체 추가·제외에 따른 경로, 입력 오류, 버킷 보호 설정, HTTPS 강제와 출력값을 검사합니다. `command = apply`도 `mock_provider` 안에서만 실행합니다. 실제 AWS 접근 및 지자체 간 권한 거부 시험은 환경 연결 후 진행합니다.
