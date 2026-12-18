# 모두타 인프라 폴더 구조 v3

[README](../README.md) · [요청 경로](../README.md#요청이-서비스에-도달하는-과정) · [배포와 복구](../README.md#배포-확인과-복구) · [AWS 신청 일정과 비용](../README.md#비용-관리)

2026년 12월 18일 기준 클라우드 아키텍처 **v0.34**를 구현할 때 사용할 저장소 구조 **v3**입니다. 예를 들어 서울 대여 서비스만 업데이트한다면 서울 overlay의 이미지 태그를 변경합니다. AWS 네트워크나 대전 서비스의 배포 설정을 바꿀 필요가 없습니다.

## 현재 저장소와 설계 범위

현재 GitHub Actions는 [PR 규칙](../.github/workflows/pr-rules.yml)을 검사하고, 관리자 웹 차트나 해당 워크플로 변경 시 [Helm 검증](../.github/workflows/admin-web-helm.yml)을 수행합니다. [기존 차트](../charts/admin-web/)는 검증용으로 보존합니다.

아래 트리는 **구현 예정인 경로를 포함한 설계도**입니다. 현재 저장소에는 Terraform·Kustomize 구성, ECR 등록 자동화, Argo CD Application과 배포 스크립트가 없습니다. 아래의 경로와 파일명은 구현 시 사용할 기준이며 존재하는 파일에만 링크를 걸었습니다.

```text
MoDuTa/infra/
├── terraform/
│   ├── bootstrap/
│   ├── environments/
│   │   ├── sandbox/
│   │   └── demo/
│   └── modules/
│       ├── network/
│       ├── iam/
│       ├── eks/
│       ├── gateway/
│       ├── rds/
│       ├── redis/
│       ├── kafka/
│       ├── ecr/
│       └── s3/
├── kubernetes/
│   ├── common/
│   │   ├── admin-web/
│   │   └── gateway/
│   ├── base/
│   │   ├── rental/
│   │   └── station/
│   ├── overlays/
│   │   ├── seoul/
│   │   └── daejeon/
│   ├── ingress/
│   ├── ai/
│   └── monitoring/
├── argocd/
│   └── apps/
├── .github/
│   └── workflows/
├── scripts/
├── charts/
│   └── admin-web/
└── docs/
```

## Terraform 환경과 파일

`terraform/`에서 AWS 자원을 정의합니다. `bootstrap/`은 공유 상태 저장소가 없을 때 최초 한 번 준비하는 구성입니다. `environments/`가 계정별 설정과 사용할 모듈을 선택하고, `modules/`는 두 환경에서 재사용할 자원 정의를 모읍니다.

- **2027년 1월 12일 코드 동결 전** — 두 환경 모두 코드 작성, 로컬 형식·정적 검증, Kubernetes YAML 렌더링 및 배포 자동화 설정 준비만 진행합니다. AWS 자원 생성과 실제 배포는 하지 않습니다.
- **동결 이후** — 사용이 승인된 환경에서만 작업합니다. `environments/sandbox/`는 별도로 승인된 최소 범위의 사전 검증용, `environments/demo/`는 부트캠프 AWS 구축·통합·부하 시험용입니다. 계정별 인증 정보와 상태 저장 위치를 분리하고 실행 계획도 환경별로 새로 만듭니다.

| 환경별 파일 | 역할 |
| --- | --- |
| `main.tf` | 해당 환경에 필요한 모듈을 호출하고 모듈 사이의 입력과 출력을 연결합니다. |
| `variables.tf` | 리전, 네트워크 범위, 워커 용량 등 환경마다 달라지는 입력과 제약을 선언합니다. |
| `outputs.tf` | 다른 구성과 검증 단계에서 참조할 클러스터 식별자 등 필요한 출력만 정의합니다. |
| `backend.tf` | 환경별 상태 저장 위치를 지정합니다. 실제 인증 정보와 상태 파일은 커밋하지 않습니다. |

### 자원별 모듈

| `terraform/modules/` 하위 | 맡는 자원과 검증 기준 |
| --- | --- |
| `network/` | 서울 리전 VPC 1개, 두 가용 영역의 서브넷, 라우팅, NAT Gateway와 보안 그룹을 구성합니다. |
| `iam/` | 이미지·모델 발행, 배포, 서비스 실행에 쓰는 역할을 분리하고 필요한 권한만 부여합니다. |
| `eks/` | 서울·대전이 공유하는 EKS 1개와 중앙·서울·대전·AI·플랫폼 노드 그룹을 관리합니다. 통합 시 그룹당 워커 1대, 부하 시 최대 2대입니다. |
| `gateway/` | CloudFront, AWS WAF Web ACL, 내부 ALB를 원본으로 사용하는 VPC Origin을 구성합니다. WAF는 과도한 요청과 비정상 요청을 차단합니다. |
| `rds/` | PostgreSQL에 업무 데이터와 발행 대기 이벤트를 보관합니다. 반납 처리와 Outbox 저장의 원자성을 확인합니다. |
| `redis/` | ElastiCache에 대여소별 재고를 캐시합니다. 지자체 코드와 대여소 ID를 조합해 키를 분리합니다. |
| `kafka/` | EKS 밖의 Kafka 전용 EC2 1대와 gp3 볼륨을 관리합니다. 재시작 전후 로그 보존 조건과 최종 삭제 시점을 구분합니다. |
| `ecr/` | 서비스별 Docker 이미지 저장소와 커밋 SHA 태그에 대한 발행·조회 권한을 관리합니다. |
| `s3/` | 로컬 검증을 마친 모델을 버전별 경로에 보관합니다. 학습 데이터와 실험 기록은 배포에서 제외합니다. |

**연결 순서** — 네트워크·권한과 EKS를 준비한 다음 AWS Load Balancer Controller와 Ingress를 구성합니다. 내부 ALB가 준비되면 식별자를 확인해 CloudFront VPC Origin에 연결합니다. Ingress가 관리하는 ALB를 Terraform에서 별도로 생성하지 않습니다.

## Kubernetes 설정

`kubernetes/`는 서비스가 실행될 위치, 이미지, 모델 버전 및 요청 경로를 관리합니다. 아래 표의 경로는 이 폴더를 기준으로 합니다.

| 경로 | 역할 |
| --- | --- |
| `common/kustomization.yaml` | 중앙에 한 번 배포할 관리자 웹, Gateway, Account, Tenant, 중앙 Rental, Billing, Payment 등의 리소스를 묶습니다. |
| `common/admin-web/` | SSR을 수행하는 Next.js 관리자 웹의 Deployment와 Service를 관리합니다. SSR 데이터도 Gateway를 통해 조회합니다. |
| `common/gateway/routes.yaml` | 중앙 워커에서 동작하는 Spring Cloud Gateway의 경로 설정입니다. 앞의 `/api`를 제거하고 공통·지자체별 업무에 따라 전달할 서비스를 선택합니다. |
| `base/rental/`, `base/station/` | 여러 지역에서 재사용할 지역 대여·반납 서비스와 대여소 서비스의 공통 YAML입니다. 전국 중복 대여를 확인하는 중앙 Rental은 `common/`에 둡니다. |
| `overlays/seoul/`, `overlays/daejeon/` | 각 지자체가 사용할 기본 리소스를 선택하고 네임스페이스, 이미지 태그와 노드 조건 차이만 적용합니다. |
| `ingress/api.yaml` | 공통 내부 ALB의 `/api` 경로를 `Prefix`로 지정해 접두사를 유지한 채 Gateway로 전달합니다. |
| `ingress/web.yaml` | 같은 ALB의 기본 `/` 요청을 Next.js로 보냅니다. 두 Ingress는 동일한 그룹과 `internal` 스킴을 사용합니다. API 우선순위 10, 웹 900은 예시입니다. |
| `ai/` | 서울·대전 수요 예측과 공용 마일리지 추천의 실행 이미지와 S3 모델 경로를 각각 관리합니다. |
| `monitoring/` | Prometheus의 지표 수집과 Grafana 대시보드를 관리합니다. 서비스별 오류율·응답 시간, Pod 수와 워커 수를 비교합니다. |

Terraform의 `gateway/`는 AWS 진입점을 구성합니다. Kubernetes의 `common/gateway/`는 인증·인가, 세션 확인, 호출 제한, 라우팅을 담당하는 애플리케이션 설정입니다. 관리자 접근은 계정 인증과 역할·소속 검증으로 통제합니다. [WAF·운영진·단말 통신의 협의 범위](../README.md#관리자와-단말-접근-정책)를 구현 전에 확인합니다.

### 공통 YAML과 지역별 차이

| 파일 | 변경할 내용 |
| --- | --- |
| `base/{rental,station}/deployment.yaml` | 기본 이미지, 컨테이너 포트, 준비 상태 검사와 배포 전략을 정의합니다. |
| `base/{rental,station}/service.yaml` | Service의 포트와 대상 Pod를 선택하는 라벨 조건을 정의합니다. |
| `base/{rental,station}/kustomization.yaml` | 해당 서비스의 Deployment와 Service를 하나의 재사용 단위로 묶습니다. |
| `overlays/{seoul,daejeon}/kustomization.yaml` | `resources`로 기본 리소스를 선택합니다. `namespace`, `images[].newTag`와 적용할 패치 경로를 지정합니다. |
| `overlays/{seoul,daejeon}/patch-node.yaml` | 지역별 Deployment를 대상으로 워커 라벨에 맞는 노드 선택 조건을 적용합니다. |

서울과 대전은 각각의 `kustomization.yaml`에서 `../../base/rental`을 참조합니다. 네임스페이스는 리소스를 구분하고 노드 선택 조건은 Pod가 실행될 워커를 정합니다. 복제본과 가용 워커가 충분하면 새 복제본의 두 AZ 분산도 확인합니다.

**변경 예시**

1. [서울만 변경하기](../README.md#서울만-변경하기)에서는 서울 overlay의 Rental 태그만 수정합니다. `images[].name`이 기본 Deployment의 이미지 이름과 일치하는지 확인한 뒤 중앙·대전과 렌더링 결과를 비교합니다.
2. 모든 지역에 공통인 상태 검사 주기를 바꿀 때는 `base/rental/deployment.yaml`을 변경합니다. 기본값을 쓰는 지역과 별도 설정을 둔 지역을 구분해 영향 범위를 검토합니다.
3. 새 지자체를 추가할 때는 데이터·정책·권한과 배포 단위를 먼저 확인합니다. 지역별 배포가 필요하면 overlay, Argo CD Application, Gateway 경로, 노드 용량을 함께 검토하고 기존 지역 경로와 버전이 유지되는지 확인합니다.

## 배포 자동화와 운영 파일

| 경로 | 역할과 구현 상태 |
| --- | --- |
| `argocd/apps/` | 구현 예정. Argo CD Application마다 승인된 `infra/main` 경로와 배포 대상을 연결합니다. `argocd/apps/seoul.yaml`은 `kubernetes/overlays/seoul`과 서울 네임스페이스를 지정합니다. |
| `.github/workflows/` | PR 규칙과 조건부 Helm 검사가 구현돼 있습니다. 향후 `manifests-check.yml`에서 중앙·지역별 YAML을 렌더링해 PR 전후를 비교할 계획입니다. |
| `scripts/` | 구현 예정. 초기 구성과 배포 확인을 자동화합니다. `smoke-test.sh`는 롤아웃 완료 후 관리자 웹과 중앙·지역 API 응답을 확인합니다. |
| `docs/` | 설계 기준, 검증 결과, 배포·복구 절차를 기록합니다. [v2 구성안](infra-v2.md)과 [기존 배포 초안](deployment.md)은 변경 이력 참고용입니다. |

서버 이미지는 서비스 저장소의 GitHub Actions에서 빌드해 ECR에 발행하고, 모델은 로컬 검증 후 GitHub Actions를 통해 S3에 올립니다. 변경할 이미지 태그나 모델 경로만 PR에 담습니다. 모델만 교체할 때는 이미지를 다시 빌드하지 않습니다. [배포 승인과 동기화 흐름](../README.md#서버와-ai-모델-배포)을 따릅니다.

## 구현 후 검증

이 절의 명령은 **설정 파일이 준비된 뒤** 사용할 예시입니다. 지금 실행 가능한 검사는 [README의 Helm 검증](../README.md#처음-시작하기)입니다.

### 코드 동결 전 로컬 검증

깨끗한 작업 사본에서 원격 상태에 연결하지 않고 두 환경을 검사합니다. 초기화 시 공급자와 모듈을 내려받을 수 있어야 합니다.

```sh
terraform fmt -check -recursive terraform
terraform -chdir=terraform/environments/sandbox init -backend=false
terraform -chdir=terraform/environments/sandbox validate
terraform -chdir=terraform/environments/demo init -backend=false
terraform -chdir=terraform/environments/demo validate

kubectl kustomize kubernetes/common
kubectl kustomize kubernetes/overlays/seoul
kubectl kustomize kubernetes/overlays/daejeon
```

PR 이전과 이후에 각각 렌더링한 결과에서 네임스페이스, 이미지, 노드 조건, Service 선택자와 포트를 대조합니다. 공통 파일을 수정했으면 모든 참조 지역을 비교하고, 지역별 변경은 대상 밖의 YAML이 같은지 확인합니다.

### 동결 후 승인된 환경에서 확인할 항목

- 대상 계정과 상태 저장 위치를 다시 확인하고 실행 계획의 생성·변경·삭제 범위를 검토합니다. 다른 계정에서 저장한 계획을 재사용하지 않습니다.
- `develop → main` PR의 전체 diff에서 미승인 변경을 확인합니다. 다른 지역의 미배포 변경이 섞이면 병합을 보류합니다.
- Argo CD의 승인 커밋·`Synced`·`Healthy`, 새 Pod의 `Ready`와 실행 버전을 확인합니다. 모델은 로드된 버전도 확인한 후 실제 응답을 검증합니다.
- 실패하면 [원인별 복구 절차](../README.md#장애가-발생하면)에 따라 대상 이미지 태그, 공통 설정, Gateway 경로 또는 모델 경로를 복원하고 다른 지역의 버전을 다시 대조합니다.
