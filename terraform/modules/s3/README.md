# AI 모델 전용 비공개 S3

[환경별 입력 예시](../../README.md#이미지와-모델-저장소-활성화) · [모의 테스트](tests/s3.tftest.hcl) · [상태 버킷 준비](../../bootstrap/README.md)

## 구현 범위

환경 루트의 `model_s3`는 기본 `null`이다. 시드니 설정의 sandbox는 로컬 모의 시험 전용이다. 승인 후 demo에서 서울 리전의 상위 AWS 공급자와 공통 태그를 사용해 승인된 모델 전용 버킷 하나를 구성한다. Terraform 상태와 잠금 파일은 별도 백엔드 버킷에서 관리한다. 백엔드 버킷을 모델 버킷으로 가져오거나 같은 이름을 지정하지 않는다.

| 모듈 입력 | 설명 |
| --- | --- |
| `environment` | 루트에서 전달하는 `sandbox` 또는 `demo` |
| `bucket_suffix` | 소문자와 숫자 8~32자. demo의 첫 생성 전에 충분히 긴 임의 식별자를 정해 고정한다. 계정 번호·이메일·비밀 값은 제외한다. |
| `model_prefixes` | 모델 식별자와 버전 상위 경로의 매핑. 최소 한 개가 필요하며 중복·상하위 경로를 거부한다. |
| `abort_incomplete_multipart_upload_days` | 기본 `null`. 양의 정수를 지정하면 `models/` 아래 미완료 멀티파트 업로드만 지정 일수 후 중단한다. |

[버킷 이름](https://docs.aws.amazon.com/AmazonS3/latest/userguide/bucketnamingrules.html)은 `moduta-<환경>-models-<접미사>`다. 사용 가능 여부는 AWS 파티션 전체에서 결정되므로 승인 후 확인한다. 충돌하면 최초 생성 전에 다른 접미사를 선택한다. 사용 중 변경은 버킷 교체와 데이터 이전 검토가 필요하다.

환경 출력 `model_s3`에서 `bucket_name`, `bucket_arn`, `bucket_region`, `model_uris`를 제공한다. `model_uris["seoul"]`은 버전 상위 URI다. Terraform은 객체나 빈 폴더를 만들지 않는다. 경로 입력을 바꿔도 기존 파일이 이동하지 않는다.

| AI팀과 협의할 모델 | 제안 경로 |
| --- | --- |
| 서울 수요 예측 | `models/seoul/{version}/` |
| 대전 수요 예측 | `models/daejeon/{version}/` |
| 공용 마일리지 추천 | `models/mileage/{version}/` |

경로는 `models/`로 시작하고 `/`로 끝난다. 각 구간에는 소문자·숫자와 단어 사이의 하이픈을 쓴다. 상위 경로에는 최소 한 글자 버전과 `manifest.json`을 붙일 공간을 남긴다. 실제 발행 시에는 모든 [객체 키의 UTF-8 길이](https://docs.aws.amazon.com/AmazonS3/latest/userguide/object-keys.html)를 버전과 파일명까지 포함해 1,024바이트 이내로 검사한다.

## 접근 제어와 보존

- 공개 접근 차단 4개를 모두 켜고 `BucketOwnerEnforced`로 ACL을 비활성화한다. 웹사이트 호스팅과 교차 계정 허용 정책을 구성하지 않는다.
- [HTTPS 전용 정책](https://docs.aws.amazon.com/AmazonS3/latest/userguide/example-bucket-policies.html)은 버킷과 모든 객체에서 `aws:SecureTransport = false`인 요청을 거부한다. `Principal = "*"`와 `s3:*`는 이 명시적 거부에만 사용한다. 별도의 읽기·쓰기 허용은 없다.
- 기본 암호화는 SSE-S3(AES256)다. sandbox와 demo 모두 단일 규칙으로 고객 제공 키(SSE-C)를 차단하고 버킷 키를 비활성화한다(`blocked_encryption_types = ["SSE-C"]`, `bucket_key_enabled = false`). 별도 KMS 키를 만들지 않는다.
- 객체는 향후 발행 단계에서 S3 Standard를 사용한다. [버전 관리](https://docs.aws.amazon.com/AmazonS3/latest/userguide/versioning-workflows.html)는 최초 활성화 후 전파를 위해 쓰기 전 15분 대기를 권장한다.
- 버전 관리는 같은 키의 덮어쓰기를 허용하면서 이전 내용을 보존한다. 현재·이전 버전 모두 자동 만료 정책이 없다. 100GB는 신청 견적 기준이며 저장 한도는 아니다. 이전 버전, 미완료 업로드, 요청과 전송량도 비용에 반영될 수 있다. [미완료 업로드 정리](https://docs.aws.amazon.com/AmazonS3/latest/userguide/mpu-abort-incomplete-mpu-lifecycle-config.html)는 최대 업로드·재시도 시간을 검토한 후에만 켠다.

### 암호화 설정 변경 시 보존 검증

AWS 작업 승인 후 기존 AI 모델 전용 버킷만 검증한다. 이관 원본(`migration-s3`)과 Terraform 원격 상태 버킷은 제외한다.

1. **적용 전 리소스 확인** — `terraform plan`에서 기존 버킷 이름·ARN·리소스 주소와 버전 관리 설정이 유지되는지 확인한다. 버킷 교체·삭제, IAM·접근 권한 변경 등 암호화 설정 외에 예상하지 못한 변경이 있으면 적용을 중단하고 재검토한다. 계획에는 Terraform이 관리하는 리소스와 설정 변경만 나타난다. 이 모듈은 개별 모델 객체를 관리하지 않으므로 계획만으로 파일 보존을 확인할 수 없다.
2. **적용 전후 버전 수집** — 적용 전에 승인된 모델 prefix별로 [ListObjectVersions](https://docs.aws.amazon.com/AmazonS3/latest/API/API_ListObjectVersions.html)의 모든 페이지를 수집하고, 적용 후 같은 버킷과 prefix에서 다시 수집한다. 조회 실패나 페이지 누락이 있으면 증빙으로 인정하지 않고 적용 또는 후속 작업을 보류한다.
3. **적용 후 대조** — 최신·이전 버전을 포함해 적용 전의 모든 `(Key, VersionId)` 쌍이 적용 후에도 있어야 한다. 새 버전 추가는 허용하되 총개수가 늘어도 기존 쌍이 하나라도 빠지면 검증 실패로 처리하고 후속 작업을 보류한다. 삭제 마커는 객체 버전과 구분하고, 예상하지 못한 삭제 마커나 최신 객체의 접근 상태 변화는 별도로 확인한다.

## 발행과 복원 설계

1. AI팀은 로컬에서 학습·검증을 완료한다. 배포용 모델 파일과 검증 메타데이터만 발행 대상으로 선정한다. 학습 데이터, MLflow 실험 기록과 Google Drive 데이터는 제외한다.
2. 향후 GitHub Actions가 사용 이력이 없는 모델별 버전을 예약한다. [조건부 쓰기](https://docs.aws.amazon.com/AmazonS3/latest/userguide/conditional-writes.html)로 `PutObject` 또는 `CompleteMultipartUpload`에 `If-None-Match: *`를 적용한다. 충돌 시 발행을 중단하고 기존 버전을 덮어쓰지 않는다. 삭제 마커가 현재 버전이면 같은 키가 다시 허용될 수 있어 발행 이력도 대조한다. 이 조건은 이번 Terraform이 강제하지 않는다.
3. 파일별 SHA-256과 업로드 결과를 대조하고 버전·객체 키·크기·체크섬·필요한 versionId를 담은 `manifest.json`을 마지막에 같은 조건으로 발행한다. manifest가 없거나 검증에 실패한 버전은 배포하지 않는다.
4. 해당 모델의 버전 경로만 바꾸는 infra PR을 검토한다. 승인 후 Argo CD가 대상 워크로드에 반영하도록 설계한다. 서비스는 manifest와 실제 모델 체크섬을 확인하고 로드된 버전과 예측·추천 결과를 검증한다. 롤백은 이전 승인 경로를 선택한다. 다른 모델과 서버 이미지 태그는 변경하지 않는다.

## 후속 최소 권한

[작업별 S3 권한](https://docs.aws.amazon.com/AmazonS3/latest/userguide/using-with-s3-policy-actions.html)은 서비스별로 필요한 객체 ARN에 한정한다. 예를 들어 서울 모델의 범위는 `<bucket_arn>/models/seoul/*`다. 실제 정책에는 환경 출력과 승인된 입력 경로를 사용한다.

- 모델 발행 역할에는 `s3:PutObject`만 기본으로 허용한다. 멀티파트 취소·재개에 필요할 때만 같은 경로에 `s3:AbortMultipartUpload`, `s3:ListMultipartUploadParts`를 추가한다. 별도 읽기 검증이 필요하면 검증 주체의 읽기 범위도 해당 경로로 제한한다. 삭제·버킷 정책 변경 권한을 제외한다.
- AI 실행 역할은 EKS Pod Identity로 모델별 서비스 계정에 연결할 예정이다. 해당 모델의 manifest와 파일에 `s3:GetObject`, 특정 versionId를 읽을 때만 `s3:GetObjectVersion`을 검토한다. 정확한 키를 알면 목록 권한이 필요 없다. 목록 조회가 필요할 때만 버킷 ARN에 `s3:ListBucket`과 `s3:prefix` 조건을 함께 적용한다. 워커 역할에는 S3 권한을 추가하지 않는다.

## 버킷 폐기

1. 발행을 중단하고 운영·롤백 경로의 참조를 먼저 이전한다. 보존 대상의 모든 버전과 manifest를 백업하고 복구 가능성을 검증한다.
2. 모듈을 활성화한 상태에서 승인된 담당자가 미완료 업로드를 중단하고 [현재 객체·모든 이전 버전·삭제 마커](https://docs.aws.amazon.com/AmazonS3/latest/userguide/empty-bucket.html)를 확인해 폐기 승인된 항목만 정리한다. 일반 객체 삭제만으로는 이전 버전이 남는다.
3. 전체 페이지를 조회해 버킷이 비었는지 확인한 후에만 `model_s3 = null` 변경을 검토한다. `force_destroy = false`여도 버킷 삭제 실패 전에 정책·버전 관리 설정이 해제될 수 있다. 실패하면 사용을 중단하고 기존 입력과 보호 설정을 복원해 실제 상태를 대조한다. 강제 삭제로 우회하지 않는다. 보존 대상이 남거나 버킷 이름 재사용 위험이 크면 버킷을 유지한다.
