# 서비스 이미지용 Private ECR

[환경별 입력 예시](../../README.md#이미지와-모델-저장소-활성화) · [모의 테스트](tests/ecr.tftest.hcl) · [배포 설계](../../../README.md#서버와-ai-모델-배포)

## 구현 범위

각 환경 루트의 `ecr` 기본값은 `null`이다. 실제 저장소는 승인을 받은 교육기관 demo에만 만든다. 모듈은 상위 AWS 공급자의 리전, 계정 제한 및 공통 태그를 상속한다. 시드니 설정의 sandbox는 로컬 모의 시험 전용이고 demo는 서울이다. 각 서비스에 전용 비공개 저장소 하나와 `Service` 태그를 만든다. 이 모듈은 교차 계정 허용 정책, Public ECR, IAM 역할 및 이미지 발행을 구성하지 않는다. 서울 demo에서만 [별도 발행 모듈](../github-oidc-ecr/)을 선택할 수 있다.

| 모듈 입력 | 설명 |
| --- | --- |
| `environment` | 루트에서 전달하는 `sandbox` 또는 `demo` |
| `services` | 하나 이상의 서버 서비스 이름 집합. 소문자·숫자와 단어 사이의 하이픈을 사용한다. 전체 저장소 이름은 256자 이하다. |
| `untagged_expiry_days` | 기본 `null`. 양의 정수를 지정한 경우에만 이 환경의 모든 대상 저장소에 미태그 이미지 만료 정책을 만든다. |

저장소 이름은 `moduta/<환경>/<서비스>`다. 중앙과 지역 Rental의 이미지 키 예시는 `rental-central`과 `rental-regional`이다. 서울·대전은 같은 지역 이미지를 참조하고 각 overlay가 태그를 선택한다. Kubernetes Service 이름 `rental`을 이미지 키로 변환하지 않는다. 기존 키를 바꾸면 삭제·생성이 계획될 수 있어 실제 키와 매핑은 협의 후 입력한다. 시민 앱과 재배치 기사 앱 자체는 등록 대상에서 제외한다.

환경 출력 `ecr.repositories["rental-regional"]`에서 `name`, `repository_url`, `arn`, `registry_id`를 얻는다. URL은 이미지 참조에, ARN은 승인한 발행 역할의 권한 범위에 사용한다. 인증 토큰은 출력하지 않는다.

## 암호화와 검사

- 저장 데이터는 AES256으로 암호화한다. [태그 불변성](https://docs.aws.amazon.com/AmazonECR/latest/userguide/image-tag-mutability.html)은 기존 태그를 덮어쓰는 푸시를 막는다. 처음부터 `latest`를 붙이거나 기존 태그를 삭제한 뒤 재발행하는 행위와 SHA 형식은 통제하지 않는다.
- [AWS Provider 6.25.0](https://github.com/hashicorp/terraform-provider-aws/blob/v6.25.0/internal/service/ecr/repository.go)의 저장소별 `scan_on_push = true`로 [기본 OS 취약점 검사](https://docs.aws.amazon.com/AmazonECR/latest/userguide/image-scanning-basic.html)를 요청한다. [AWS는 이 API 인수를 폐지할 예정](https://docs.aws.amazon.com/AmazonECR/latest/APIReference/API_CreateRepository.html)이다. 레지스트리 전체의 검사 방식·필터나 유료 Inspector 설정을 이 모듈에서 바꾸지 않는다.
- 승인 후 서울 리전의 기존 레지스트리 정책과 필터, 지원 OS, 실제 검사 개시와 `DescribeImageScanFindings` 결과를 확인한다. 이미 고급 검사가 설정된 계정의 비용과 실제 검사 범위도 확인한다. 검사 요청만으로 취약 이미지 배포가 차단되지는 않는다.

## 발행과 롤백 설계

1. 향후 서비스별 GitHub Actions가 승인한 커밋의 전체 SHA와 태그를 대조하고 `latest`·임의 태그를 거부한다. `<repository_url>:<commit_sha>`를 한 번 발행하고 digest, 소스 커밋과 검사 결과를 보관한다. 재시도 시 기존 digest가 다르면 중단한다.
2. [ECR 푸시 권한](https://docs.aws.amazon.com/AmazonECR/latest/userguide/image-push-iam.html)은 발행 역할에만 부여한다. `ecr:GetAuthorizationToken`은 저장소 ARN으로 제한할 수 없어 이 작업만 `Resource = "*"`로 분리한다. `ecr:BatchCheckLayerAvailability`, `ecr:InitiateLayerUpload`, `ecr:UploadLayerPart`, `ecr:CompleteLayerUpload`, `ecr:PutImage`, `ecr:BatchGetImage`는 승인한 저장소 ARN에만 허용한다. 이미지 삭제와 정책 변경 권한은 제외한다.
3. Kustomize의 해당 서비스 태그만 변경하는 infra PR을 거쳐 Argo CD로 배포할 예정이다. 롤백 시 이전 승인 SHA 태그가 원래 digest를 가리키는지 확인하고 그 변경만 되돌린다. 다른 지자체 설정과 S3 모델 경로를 유지한다. 워커는 기존 `AmazonEC2ContainerRegistryPullOnly`를 유지한다.

## 보존과 정리

신청한 10GB는 비용 산정 기준이다. 용량 제한이나 자동 정리 기준으로 사용하지 않는다. 승인 전에는 정책을 생략하고 현재 배포·롤백 digest에 태그를 유지한다.

1. [수명 주기 정책](https://docs.aws.amazon.com/AmazonECR/latest/userguide/LifecyclePolicies.html)을 켜기 전 실행 중인 Pod, 배포 설정, 이전 릴리스와 다른 지자체의 digest를 대조한다. 미태그라도 digest로 사용 중이면 태그를 확보하거나 정책 도입을 보류한다. 실행 중인 컨테이너도 재시작·증설 때 이미지가 필요하다.
2. 미태그 만료는 태그를 뗀 날이 아닌 **푸시 시각**을 기준으로 한다. 오래된 이미지가 바로 대상이 될 수 있다. 미리보기에서 멀티 아키텍처 인덱스와 하위 이미지, 서명·SBOM 등 참조 아티팩트까지 확인한다. 인덱스가 참조하는 이미지는 인덱스 정리가 선행돼야 하고 원본 삭제로 관련 아티팩트도 정리될 수 있다. 모든 대상 서비스가 동의한 경우에만 일수를 지정한다.
3. 저장소 폐기 전 발행을 중단하고 [역할별 권한을 회수](../github-oidc-ecr/README.md#권한-회수)한 뒤 참조를 이전한다. 복구에 필요한 이미지·관련 아티팩트를 별도 보존하고 복원 가능성을 검증한다. 승인된 담당자가 불필요한 태그·인덱스·이미지를 정리하고 저장소가 비었는지 확인한다. 그 뒤 서비스 키를 제거하거나 마지막 저장소라면 `ecr = null` 변경을 검토한다. `force_delete = false`를 유지한다.
