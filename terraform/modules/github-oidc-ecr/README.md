# GitHub OIDC 기반 Private ECR 발행 권한

[demo 입력](../../environments/demo/variables.tf) · [모듈 연결](../../environments/demo/main.tf) · [정책 검사](tests/github-oidc-ecr.tftest.hcl) · [역할 회수 시험](../../environments/demo/tests/github-oidc-ecr.tftest.hcl)

교육기관의 서울 demo에서만 선택한다. 기본값 `github_ecr_publisher = null`이면 공급자·역할·정책이 모두 0개이고 출력은 `null`이다. ECR을 켜도 권한을 자동으로 부여하지 않는다. EKS가 없어도 동작한다. 시드니 설정의 sandbox에는 입력과 연결이 없고 개인 AWS 프리티어를 사용하지 않는다.

## 승인과 입력

1. **승인 범위** — 서비스 담당자와 인프라 담당자가 GitHub 저장소, 이미지 소유권, ECR 서비스 키를 대조한다. [demo 승인표](../../environments/demo/github-ecr-approvals/outputs.tf)의 `approved_services_by_repository`만 별도 코드 리뷰로 변경한다. 이 모듈은 입력 변수가 없고 승인 데이터만 반환한다. 아래 20개 키가 승인 범위다. 승인표에 키를 추가해도 역할이나 정책이 생기지 않는다.
2. **발행 요청** — 승인 후 운영자는 `github_ecr_publisher.services_by_repository`에 필요한 키만 요청한다. 승인표는 요청 객체나 tfvars로 변경할 수 없다. 요청을 받는 demo와 발행 모듈에서 저장소별 승인 범위를 검사한다. ECR에 있는 키라도 다른 저장소 소유이거나 미승인이면 요청 전체를 거부한다. 승인표와 요청 각각에서 같은 키를 여러 번 등록할 수 없다.
3. **권한 확인** — 실제 요청이 승인 범위의 일부라면 그 부분만 정책과 출력에 반영한다. 예를 들어 중앙·지역 이미지가 모두 승인된 backend가 지역 이미지만 요청하면 `rental-regional`의 ARN 하나만 발행 대상이다. `ecr.services`는 저장소 목록이며 승인 근거로 쓰지 않는다.

| 소유 저장소 | 구분 | ECR 서비스 키 |
| --- | --- | --- |
| `MoDuTa/backend` | 중앙 12종 | `account`, `billing`, `gateway`, `mileage`, `notification`, `payment`, `policy`, `rental-central`, `settlement`, `simulator`, `statistics`, `tenant` |
| `MoDuTa/backend` | 서울·대전 공용 지역 7종 | `bike`, `field-ops`, `integration`, `prediction`, `rental-regional`, `report`, `station` |
| `MoDuTa/admin-web` | 관리자 웹 1종 | `admin-web` |

`prediction`은 backend 지역 서비스다. AI 추론 서버의 운영 이미지는 미확정이므로 `MoDuTa/ai-backend`에 승인 키나 역할을 부여하지 않는다. [독립 승인표 검사](../../environments/demo/tests/github-ecr-inventory.tftest.hcl)는 이 모듈의 정책 JSON과 demo ECR 출력을 모의 환경에서 대조하고 두 역할의 개별 회수를 확인한다.

배포 담당자가 사전 확인한 서울 demo에는 ECR 20개가 있으며 GitHub OIDC 공급자와 두 발행 역할은 아직 없다. 이 작업에서 AWS에 접속하거나 실제 권한을 구성하지 않았다. 서비스 저장소에서도 별도 승인이 필요하다. 두 저장소의 `ci/ecr-approval.json`은 `account_id = null`, `targets = {}` 상태다. 서비스 담당자는 빌드 대상과 허용 키를 1대1로 연결하고 Terraform 출력과 계정·역할 ARN·요청 목록을 대조한 후에만 `ECR_PUBLISH_ENABLED` 활성화를 검토한다.

계정 담당자가 [IAM OIDC 공급자](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_roles_providers_create_oidc.html) 목록에서 같은 계정의 `https://token.actions.githubusercontent.com` 등록 여부와 소유자를 먼저 확인한다. 역할별로 서비스 담당자와 GitHub 저장소, ECR 키, 발행 워크플로, 복구 담당자를 확정한다.

| 선택 | 필요한 확인 |
| --- | --- |
| 기존 공급자 재사용 | `existing_provider_arn`에 승인된 같은 계정의 정확한 ARN을 넣는다. 실제 발급자, STS audience와 공유 범위를 대조한다. 이 모듈은 ARN만 참조하며 가져오기, 변경, 삭제를 하지 않는다. |
| 새 공급자 한 개 생성 | 해당 URL이 계정에 없고 생성을 승인한 경우에만 `create_provider = true`를 지정하고 기존 ARN을 생략한다. audience는 `sts.amazonaws.com`만 등록한다. 지문을 고정하거나 Terraform에서 외부 인증서를 조회하지 않는다. |

아래는 기존 공급자를 재사용한다고 가정한 **가상 발행 요청**이다. 실제 적용 입력으로 사용하지 않는다. 기존 ECR 목록은 유지하고 요청 대상만 선택한다.

```hcl
github_ecr_publisher = {
  existing_provider_arn = "arn:aws:iam::000000000000:oidc-provider/token.actions.githubusercontent.com"
  services_by_repository = {
    "MoDuTa/backend"   = ["rental-regional"]
    "MoDuTa/admin-web" = ["admin-web"]
  }
}
```

- 서비스 키는 [ECR 모듈](../ecr/)에 존재해야 한다. 목록은 비워 둘 수 없으며 같은 키를 두 번 지정하거나 다른 발행 역할과 공유할 수 없다. backend는 한 역할에 승인한 여러 이미지를 묶는다. 중앙 Rental과 지역 Rental은 별도 이미지이고 서울·대전은 같은 지역 이미지를 사용한다. Kubernetes Service 이름 `rental`로 키를 추론하거나 기존 ECR을 개명하지 않는다.
- `demo`는 `module.ecr[0].repositories`에서 ARN을 전달한다. 계정, 서울 리전과 `moduta/demo/<서비스 키>` 경로를 대조한다. 역할과 정책의 Terraform 주소는 GitHub 저장소 전체 이름을 사용한다. ARN이 결정되기 전에도 서비스 키를 검증할 수 있다.
- `github_ecr_publisher["MoDuTa/backend"]` 출력에는 `role_arn`과 검증을 통과한 요청의 `repository_arns`만 담긴다. 계정 내 기존 역할과의 충돌을 먼저 확인한다. EKS 관리자·워커·CNI·클러스터 및 Controller 역할은 재사용하지 않는다.

## 신뢰와 권한 경계

검증한 GitHub 소유자 ID는 `356139991`이다. 저장소별 [OIDC 설정](https://docs.github.com/en/rest/actions/oidc)에서 사전 확인한 backend와 admin-web은 모두 `use_default=true`, `use_immutable_subject=true`이다. 승인 직전에도 개인 인증으로 다음 읽기 전용 조회를 반복한다. 토큰을 발급하거나 출력하지 않는다.

```sh
for repo in backend admin-web; do
  gh api "repos/MoDuTa/$repo" --jq '{full_name,owner_id:.owner.id,id}'
  gh api "repos/MoDuTa/$repo/actions/oidc/customization/sub" --jq '{use_default,use_immutable_subject,include_claim_keys}'
done
```

| GitHub 저장소 | 저장소 ID | 전용 역할 이름 | 발행 후보 |
| --- | --- | --- | --- |
| `MoDuTa/backend` | `1456322366` | `moduta-demo-github-ecr-backend` | 중앙 및 지역 서버 이미지 19종 중 요청한 키 |
| `MoDuTa/admin-web` | `1456322448` | `moduta-demo-github-ecr-admin-web` | 관리자 웹 이미지 |

조회 실패, 이름·ID 변경, 사용자 정의 subject 또는 설정 차이가 있으면 발행을 중단하고 재검토한다. 이름만 있는 형식을 추가로 허용하지 않는다. `infra`, `mobile-app`, `worker-app`과 모델 업로드용 권한은 제외한다.

[GitHub의 ID 포함 subject](https://docs.github.com/en/actions/reference/security/oidc)와 [AWS가 지원하는 조건 키](https://docs.aws.amazon.com/IAM/latest/UserGuide/reference_policies_iam-condition-keys.html)를 사용한다. 단일 공급자 ARN에 `sts:AssumeRoleWithWebIdentity`만 허용한다. `StringEquals`로 `aud=sts.amazonaws.com`, `repository_owner_id`, `repository_id`, `ref=refs/heads/main`과 정확한 `sub`를 모두 요구한다. 예를 들어 backend의 유일한 subject는 `repo:MoDuTa@356139991/backend@1456322366:ref:refs/heads/main`이다.

[발행용 인라인 정책](main.tf)은 토큰 조회 `ecr:GetAuthorizationToken`에만 전체 리소스를 사용한다. [ECR 발행 작업 6개](https://docs.aws.amazon.com/AmazonECR/latest/userguide/image-push-iam.html)는 해당 역할의 승인 ARN에만 허용한다. 이미지 삭제, 저장소 생성·삭제·설정 변경, 역할 전달·전환과 S3·EKS·Terraform 상태 접근 권한은 부여하지 않는다. 워커의 PullOnly 권한은 유지한다.

## 권한 회수

1. 해당 발행 Job과 대기 중인 재시도를 중지한다. 이미 발급한 세션의 만료와 [긴급 회수 필요성](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_roles_use_revoke-sessions.html)을 확인한다. 다른 역할이 사용하는 계정 공유 공급자를 삭제해 회수하지 않는다.
2. 발행 요청에서 해당 키를 먼저 빼고 그 역할의 마지막 키라면 요청에서 GitHub 저장소 항목을 제거한다. `ecr.services`는 유지한다. 대상 정책 축소 또는 해당 역할·정책 삭제만 계획되고 나머지 역할, 공급자와 ECR이 유지되는지 확인한다. 승인표만 먼저 줄이면 기존 요청 전체가 검증에서 차단되어 실제 권한이 남을 수 있다.
3. 전체 마지막 역할까지 회수할 때 외부 공급자 재사용 모드에서는 `github_ecr_publisher = null`로 되돌린다. 직접 생성한 경우에는 이 변경이 공급자 삭제를 포함해 [prevent_destroy](https://developer.hashicorp.com/terraform/language/meta-arguments/lifecycle)로 차단된다. 계정 담당자가 공유 사용처와 상태 백업을 확인하고, 공급자를 보존하는 별도 관리 이관을 승인·완료한 뒤 역할만 제거한다. 관리 모드를 단순 전환하거나 보호 설정과 모듈 코드를 삭제하지 않는다.
4. 승인된 회수 작업 후 해당 경로의 접근 거부와 나머지 역할의 정상 동작을 확인한다. 재요청을 막으려면 별도 리뷰로 승인표에서도 키를 제거한다. 담당 저장소가 바뀌면 회수와 거부 확인 후 승인표의 소유자를 변경하고 새 소유자가 요청한다. 저장소 자체 폐기는 별도 [ECR 정리 절차](../ecr/README.md#보존과-정리)를 따른다.

## 승인 후 시험

저장소 루트의 `./scripts/check-terraform.sh`는 입력 검증과 모의 정책 JSON, 역할별 회수 결과를 검사한다. 아래 실환경 시험과 서비스 저장소의 발행 자동화는 아직 수행하지 않았다.

- **발행 Job** — [GitHub와 AWS의 OIDC 구성](https://docs.github.com/en/actions/how-tos/secure-your-work/security-harden-deployments/oidc-in-aws)을 검토한다. 보호된 `main`의 `push`에만 연결하고 발행 Job에만 토큰 발급 권한을 준다. main subject만으로 특정 워크플로, 이벤트, 리뷰 완료나 이미지 내용을 증명할 수 없다. 워크플로 변경을 검토하고 `pull_request_target`, 신뢰할 수 없는 PR 코드·산출물, 임의 ref 체크아웃을 차단한다. 인프라 PR 검증에는 발행 권한이 없다.
- **STS** — 승인한 저장소와 main의 조합만 역할을 얻는지 확인한다. 다른 저장소·포크, 잘못된 audience·ID, develop·기능 브랜치·태그, 일반 PR 및 environment subject는 거부돼야 한다. 실제 토큰과 임시 자격 증명을 로그에 남기지 않는다.
- **ECR** — 요청한 ARN의 발행과 확인을 시험한다. 승인했으나 요청에서 제외한 키, backend와 admin-web 사이의 교차 요청, ai-backend의 요청, 미승인 ARN, 삭제·정책 변경·역할 전환과 S3 접근 거부를 점검한다. 저장소 정책과 추가 연결 정책 등 별도 권한도 대조한다.
- **태그와 복구** — 불변성은 기존 태그 덮어쓰기를 막는다. 최초 `latest`나 임의 태그는 IAM과 불변성만으로 차단되지 않는다. 후속 발행 단계에서 전체 커밋 SHA만 허용하고 재시도 시 동일 digest를 확인한다. 다르면 중단한다. SHA·digest·검사 결과와 직전 승인 digest를 보존한다. 복구는 이전 승인 이미지 참조로 되돌리는 별도 변경으로 검증한다. S3 모델 발행과 GitOps PR 자동화, Argo CD 동기화는 후속 작업이다.
