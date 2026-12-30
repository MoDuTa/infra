# 모두타 인프라 폴더 구조 v3

[README](../README.md) · [요청 경로](../README.md#요청이-서비스에-도달하는-과정) · [배포와 복구](../README.md#배포-확인과-복구) · [AWS 신청 일정과 비용](../README.md#비용-관리)

클라우드 아키텍처 **v0.45**에도 기존 저장소 구조 **v3**를 유지합니다. 예를 들어 서울 대여 서비스만 업데이트한다면 서울 overlay의 이미지 태그를 변경합니다. AWS 네트워크나 대전 서비스의 배포 설정을 바꿀 필요가 없습니다.

## 현재 저장소와 설계 범위

GitHub Actions는 [PR 규칙](../.github/workflows/pr-rules.yml)과 [인프라 CI](#인프라-ci)를 실행하고, 관리자 웹 차트나 해당 워크플로 변경 시 [Helm 검증](../.github/workflows/admin-web-helm.yml)을 수행합니다. [기존 차트](../charts/admin-web/)는 검증용으로 보존합니다.

아래 트리는 **구현 예정인 경로를 포함한 설계도**입니다. [Terraform 네트워크·IAM·EKS·ECR·모델 S3·RDS·Redis·Kafka 전용 EC2 코드와 로컬 검사](../terraform/README.md)를 구현했습니다. 두 환경 모두 IAM·EKS, ECR, 모델 S3, RDS, Redis와 Kafka는 기본 비활성입니다. demo 전용 Controller와 GitHub OIDC 이미지 발행 권한도 기본 비활성입니다. Controller와 공유 내부 ALB용 Ingress의 Kustomize 구성은 로컬에서 검증하며 실제 구축은 승인 대기입니다. [서비스별 GitOps 구성과 복구 도구](../argocd/README.md)는 기본 비활성 상태입니다. 서비스 저장소에서 이미지 빌드와 선택 발행을 담당합니다.

```text
MoDuTa/infra/
├── terraform/
│   ├── bootstrap/
│   ├── environments/
│   │   ├── sandbox/
│   │   └── demo/
│   │       └── github-ecr-approvals/
│   └── modules/
│       ├── network/
│       ├── iam/
│       ├── eks/
│       ├── alb-controller/
│       ├── node-access/
│       ├── gateway/
│       ├── rds/
│       ├── redis/
│       ├── kafka/
│       ├── ecr/
│       ├── github-oidc-ecr/
│       ├── s3/
│       └── migration-s3/
├── kubernetes/
│   ├── common/
│   │   ├── admin-web/
│   │   └── gateway/
│   ├── base/
│   │   ├── rental-regional/
│   │   └── station/
│   ├── overlays/
│   │   ├── seoul/
│   │   └── daejeon/
│   ├── controller/
│   ├── ingress/
│   ├── ai/
│   ├── metrics/
│   └── monitoring/
├── argocd/
│   ├── projects/
│   ├── apps/
│   ├── approval.json
│   └── releases.json
├── .github/
│   └── workflows/
├── scripts/
│   ├── check-kafka-outbox.sh
│   └── kafka-outbox/
├── charts/
│   └── admin-web/
└── docs/
```

## Terraform 환경과 파일

`terraform/`에서 AWS 자원을 정의합니다. [`bootstrap/`](../terraform/bootstrap/README.md)에는 승인 후 demo 전용 상태 저장소를 준비할 때의 확인 사항을 기록합니다. `environments/`가 계정별 설정과 사용할 모듈을 선택하고, `modules/`는 자원별 정의를 모읍니다.

- **로컬 검증과 조기 시험** — 2027년 1월 12일은 코드 동결일입니다. AWS 사용 승인 전에는 코드 작성, 로컬 정적·모의 검증, Kubernetes YAML 렌더링과 배포 자동화 설정 준비만 진행합니다. 2026년 12월 29일과 2027년 1월 6일의 [조기 시험](../README.md#aws-사용-신청-일정)은 별도 승인이 필요합니다.
- **sandbox** — 시드니(`ap-southeast-2`) 설정의 정적 검사·모의 시험 전용입니다. 개인 AWS 프리티어 계정은 사용하지 않습니다. 자격 증명이나 S3 백엔드를 연결하지 않으며 계정·상태 설정은 demo와 분리합니다. [운영 방침과 코드상 제약](../terraform/README.md#sandbox-검증-경계)을 구분합니다.
- **demo** — 교육기관의 승인 후 서울(`ap-northeast-2`)에서 v0.45에 따라 구축하고 통합·부하·복구 시험을 진행합니다. 계정·시간·자원 범위를 확인하고 실제 사용 계획은 demo에서만 만듭니다.

| 환경별 파일 | 역할 |
| --- | --- |
| `main.tf` | 환경별 공급자 리전을 고정하고 필요한 모듈을 호출합니다. 모듈 사이의 입력과 출력을 연결합니다. |
| `variables.tf` | 네트워크 범위, AZ, 워커 용량, 서비스 목록, 모델 경로, DB·캐시 사양, Kafka AMI·인스턴스·볼륨과 각 클라이언트 SG 등 환경마다 달라지는 입력과 제약을 선언합니다. |
| `outputs.tf` | 다른 구성과 검증 단계에서 참조할 클러스터 식별자 등 필요한 출력만 정의합니다. |
| `backend.tf` | 환경별 상태 키와 리전을 분리합니다. sandbox에서는 `init -backend=false`로만 검사합니다. 실제 인증 정보와 상태 파일은 커밋하지 않습니다. |

### 자원별 모듈

| `terraform/modules/` 하위 | 맡는 자원과 검증 기준 |
| --- | --- |
| [`network/`](../terraform/modules/network/README.md) | VPC 1개, 두 AZ의 서브넷 6개와 기본 SG를 관리합니다. sandbox는 라우팅 테이블 3개와 NAT·EIP·S3 Endpoint 각 0개, demo는 테이블 4개와 AZ별 NAT·EIP 각 1개를 구성합니다. demo의 두 워크로드 테이블만 S3 Gateway Endpoint 1개를 공유합니다. |
| `iam/` | EKS 제어 영역·워커·CNI 역할을 분리합니다. 이미지 발행 역할과 분리하며 모델 발행·AI 실행 역할은 후속 작업입니다. |
| `eks/` | 서울·대전이 공유하는 EKS 1개와 중앙·서울·대전·AI·플랫폼 노드 그룹을 관리합니다. 통합 시 그룹당 워커 1대, 부하 시 최대 2대입니다. |
| [`alb-controller/`](../terraform/modules/alb-controller/README.md) | demo에 Controller 전용 IAM 역할·정책, Pod Identity 연결과 ALB 전용 SG·통신 규칙을 구성합니다. 중앙 워커의 대상 SG는 `eks/`에서 관리합니다. |
| `node-access/` | [노드 접근 정책](../terraform/modules/node-access/)은 EKS 전용 SG와 수동 SG를 목적지별로 검증해 RDS·Redis·Kafka의 기존 수신 규칙에 전달합니다. 두 환경의 기본값은 `node_data_access = {}`입니다. |
| `gateway/` | 후속 구현 예정. CloudFront·AWS WAF·VPC Origin을 연결하고 과도한 API 요청과 외부 `/api/device/*` 요청 차단을 검증합니다. |
| `rds/` | [사설 PostgreSQL 한 대](../terraform/modules/rds/)에 TLS와 관리형 암호, 백업과 삭제 보호를 적용합니다. [배포 전 증설·백업 검사](../terraform/modules/rds/README.md#배포-전-필수-변경-검사)와 서비스별 권한, 반납 처리와 Outbox 저장의 원자성을 확인합니다. |
| `redis/` | [Redis OSS 한 대](../terraform/modules/redis/)에 TLS와 기존 RBAC 그룹을 연결합니다. 전용 `redis7` 그룹으로 세션·한도 키의 조기 축출을 막습니다. F-TNT-13·D-TNT-14에 따라 Tenant만 지자체 상태를 갱신하고 지도 조회에서 참고합니다. 일반 지도·검색 응답을 캐시하지 않으며 대여·구매는 각각 Rental·Billing의 사본으로 판단합니다. |
| `kafka/` | [공유 Kafka 전용 EC2](../terraform/modules/kafka/) 1대를 EKS 밖의 첫 워크로드 사설 서브넷에 배치합니다. demo는 암호화 gp3 루트 30GiB에 OS·로그·메타데이터를 함께 보관합니다. 설치와 실제 연동은 승인 후 진행합니다. |
| `ecr/` | [서비스별 Private ECR](../terraform/modules/ecr/)에 태그 불변성, AES256, 기본 푸시 검사와 선택형 미태그 정리를 설정합니다. SHA 검증은 발행 단계에서 담당합니다. |
| [`github-oidc-ecr/`](../terraform/modules/github-oidc-ecr/) | 서울 demo에만 연결합니다. 기본 `null`이며 EKS와 독립적입니다. GitHub 공급자 하나를 생성하거나 재사용하고, 저장소별 main 역할에 [별도 승인표](../terraform/environments/demo/github-ecr-approvals/outputs.tf) 범위 안에서 요청한 ECR ARN만 연결합니다. |
| `migration-s3/` | [이관 원본 전용 S3](../terraform/modules/migration-s3/)의 비공개 버킷과 지자체별 경로를 정의합니다. 환경 연결·IAM 권한 부여·자동 파기는 별도로 진행합니다. |
| `s3/` | [모델 전용 S3](../terraform/modules/s3/)의 접근 차단·HTTPS·암호화·버전 관리와 모델별 URI를 구성합니다. 백엔드 버킷과 분리하며 Terraform으로 파일을 올리지 않습니다. |

**승인 후 연결 순서** — demo 네트워크·권한과 EKS를 준비하고 cert-manager, Controller와 웹훅 TLS를 확인합니다. 대상 Service를 준비하고 두 Ingress에 같은 ALB 전용 SG와 두 워크로드 서브넷을 지정합니다. [등록 준비 조건](../kubernetes/ingress/README.md)에 따라 대상 그룹 연결을 확인한 뒤 애플리케이션 Pod를 시작합니다. Controller가 ALB·리스너·대상 그룹을 관리합니다. ALB의 수신은 기본 차단합니다. 후속 VPC Origin 연결 시 승인된 출발지에 한해 전용 SG를 변경합니다.

## Kubernetes 설정

`kubernetes/`는 서비스가 실행될 위치, 이미지, 모델 버전 및 요청 경로를 관리합니다. 아래 표의 경로는 이 폴더를 기준으로 합니다. Controller·Ingress와 중앙·지역의 서비스별 설정을 구현했습니다. AI는 독립 버전 검사 단계이며 Zipkin은 수동 승인 전 검토 단계입니다.

| 경로 | 역할 |
| --- | --- |
| `common/<모듈>/kustomization.yaml` | 관리자 웹과 중앙 백엔드 12종이 각자 독립된 경로를 사용합니다. |
| `common/admin-web/` | SSR을 수행하는 Next.js 관리자 웹의 Deployment와 Service를 관리합니다. SSR 데이터도 Gateway를 통해 조회합니다. |
| `common/gateway/routes.yaml` | 미배포 시 `{}`를 유지합니다. 배포 시 [지역 번호와 상태](gateway-regions.md)를 `moduta.gateway.regions`에 기록합니다. Gateway가 주소를 생성하며 파일 로딩과 두 Pod의 실제 처리는 별도 확인합니다. |
| `base/rental-regional/`, `base/station/` | 지역 대여·반납 서비스와 대여소 서비스의 공통 YAML입니다. Station은 Rental의 `EV-RNT-05`를 받아 지자체·대여소별 재고를 저장합니다(F-STN-06). 전국 중복 대여를 확인하는 중앙 Rental은 `common/`에 둡니다. |
| `overlays/seoul/`, `overlays/daejeon/` | 각 지자체가 사용할 기본 리소스를 선택하고 네임스페이스, 이미지 태그와 노드 조건 차이만 적용합니다. |
| [`controller/`](../kubernetes/controller/README.md) | `kube-system`의 AWS Load Balancer Controller 설치 구성입니다. 플랫폼 노드에서 전용 Pod Identity를 사용합니다. |
| [`ingress/api.yaml`](../kubernetes/ingress/api.yaml) | 우선순위 `10`으로 `/api`를 `Prefix`로 지정해 접두사를 유지한 채 `central/gateway:8080`에 전달합니다. |
| [`ingress/web.yaml`](../kubernetes/ingress/web.yaml) | 같은 내부 ALB에서 우선순위 `900`으로 나머지 `/` 요청을 Next.js에 전달합니다. `central/admin-web:80` → Pod 3000은 [연동 제안](../kubernetes/ingress/README.md)입니다. |
| `ai/` | 서울·대전 수요 예측과 공용 마일리지 추천의 실행 이미지와 S3 모델 경로를 각각 관리합니다. |
| `monitoring/` | [Zipkin](monitoring-zipkin.md)은 `zipkin/runtime`과 별도 승인용 `zipkin/review`로 나눕니다. |
| `metrics/` | [Prometheus·Grafana](monitoring-prometheus-grafana.md)의 자체 수집과 네 대시보드를 준비합니다. 업무·클러스터 수집은 추가 승인 대상입니다. |

### 요청 경로와 접근 정책

[README의 요청 경로도](../README.md#요청이-서비스에-도달하는-과정)에서 실선은 요청, 점선은 설정 관계입니다. 향후 Terraform의 `gateway/`에서 CloudFront와 WAF를 연결합니다. 허용된 외부 요청만 VPC Origin을 통해 내부 ALB에 도달하도록 설계합니다. Kubernetes의 `common/gateway/`는 Spring Cloud Gateway의 인증·인가, 활성 세션 확인, 호출 제한과 라우팅을 설정합니다.

- **시민 대여** — 로그인한 시민의 `/api/me/rental/...` 요청에서 인증 정보와 `X-Tenant-ID: 001`을 Gateway까지 전달합니다. `001`은 서울을 가정한 예시이며 권한 검증은 별도로 합니다. ALB는 경로를 유지하고 Gateway가 선두 `/api`만 한 번 제거합니다.
- **관리자** — 일반 관리자 웹과 플랫폼 운영진 전용 `/api/ops/*` 모두 고정 IP·허용 IP 대역 제한을 두지 않으며 VPN을 전제하지 않습니다. 계정 인증, 역할 기반 인가, 소속 지자체 및 데이터 접근 권한 검증을 적용합니다. 운영진 API는 운영진 역할과 해당 작업 권한을 요구합니다.
- **AWS WAF** — Rate-based Rule로 과도한 API 요청을 차단하고 URI Path 규칙으로 외부 `/api/device/*` 접근을 차단합니다. 차단 임계치와 세부 탐지 조건은 협의 중입니다. [서울 리전 공개 견적](../README.md#공통-인프라)의 세전 총액 267.78 USD에는 WAF 7.72 USD가 포함됩니다. WAF 구현과 실제 요청량 검증은 후속 작업입니다.
- **내부 단말 통신** — 실물 단말 도입 전까지 시뮬레이터는 외부 CloudFront를 거치지 않고 내부 Gateway로 직접 요청합니다. 백엔드 D-GWY-15·16과 [관리자와 단말 접근 정책](../README.md#관리자와-단말-접근-정책)에 맞춰 외부 경로 차단과 내부 통신을 따로 시험합니다.

### 공통 YAML과 지역별 차이

| 파일 | 변경할 내용 |
| --- | --- |
| `base/{rental-regional,station}/runtime/pods.yaml` | 기본 이미지, 컨테이너 포트, 준비 상태 검사와 배포 전략을 정의합니다. |
| `base/{rental-regional,station}/service.yaml` | Service의 포트와 대상 Pod를 선택하는 라벨 조건을 정의합니다. |
| `base/{rental-regional,station}/kustomization.yaml` | Service만 기본 포함합니다. 승인된 배포에서만 별도 runtime 경로를 추가합니다. |
| `overlays/{seoul,daejeon}/<모듈>/kustomization.yaml` | 네임스페이스와 공통 리소스를 선택합니다. 승인된 이미지의 URI·태그·digest와 노드 및 지자체 번호 패치를 적용합니다. |

서울과 대전은 각각의 `kustomization.yaml`에서 `../../../base/rental-regional`을 참조합니다. 네임스페이스는 리소스를 구분하고 노드 선택 조건은 Pod가 실행될 워커를 정합니다. 복제본과 가용 워커가 충분하면 새 복제본의 두 AZ 분산도 확인합니다.

**변경 예시**

1. [서울만 변경하기](../README.md#서울만-변경하기)에서는 서울 Rental의 발행 기록과 전용 overlay만 수정합니다. `images[].name`이 기본 Deployment의 이미지 이름과 일치하는지 확인한 뒤 중앙·대전과 렌더링 결과를 비교합니다.
2. 모든 지역에 공통인 종료 유예 시간을 바꿀 때는 `base/rental-regional/runtime/pods.yaml`을 변경합니다. 기본값을 쓰는 지역과 별도 설정을 둔 지역을 구분해 영향 범위를 검토합니다.
3. 새 지자체를 추가할 때는 데이터·정책·권한과 배포 단위를 먼저 확인합니다. 지역별 배포가 필요하면 overlay, Argo CD Application, Gateway 경로, 노드 용량을 함께 검토하고 기존 지역 경로와 버전이 유지되는지 확인합니다.

## 배포 자동화와 운영 파일

| 경로 | 역할과 구현 상태 |
| --- | --- |
| [argocd/](../argocd/README.md) | AppProject 3개와 Application 27개를 별도 검토용 입력으로 둡니다. [서울 Rental](../argocd/apps/seoul-rental.yaml.in)은 해당 서비스의 `main` 경로 한 곳만 참조합니다. |
| `.github/workflows/` | PR 규칙, Terraform·ALB·GitOps·Kafka·모니터링 검증과 조건부 Helm 검사를 실행합니다. |
| `scripts/` | [Terraform](../scripts/check-terraform.sh), [Controller와 Ingress](../scripts/check-alb.sh), [렌더링 비교와 복구 회귀](../scripts/check-gitops.sh)를 각각 검증합니다. |
| [scripts/kafka-outbox/](../scripts/kafka-outbox/README.md) | 반납 이벤트와 Outbox 연동(WBS 4.3.1.3.3), [소비 지연 및 브로커 복구 시험](../scripts/kafka-outbox/recovery.md)(4.3.1.3.4·4.3.1.3.5)을 관리합니다. [실행 스크립트](../scripts/check-kafka-outbox.sh)는 로컬과 CI에서 공통으로 사용합니다. |
| [tests/tenant-data/](../tests/tenant-data/README.md) | 기존 Station과 관리자 인증 환경을 재사용해 업무 데이터 잔류와 전용 시험 데이터 복원을 검사합니다. 관련 경로를 변경한 PR에서 `Tenant data validation`이 실행됩니다. |
| `docs/` | 설계 기준, 검증 결과, 배포·복구 절차를 기록합니다. [v2 구성안](infra-v2.md)과 [기존 배포 초안](deployment.md)은 변경 이력 참고용입니다. |

서비스 저장소는 보호된 main에서 전체 SHA로 이미지를 빌드하고 승인된 대상만 발행합니다. 실제 발행과 모델 S3 업로드는 대기 중입니다. 변경할 이미지 태그나 모델 경로만 PR에 담습니다. 모델만 교체할 때는 이미지를 다시 빌드하지 않습니다. [배포 승인과 동기화 흐름](../README.md#서버와-ai-모델-배포)을 따릅니다.

## 구현 후 검증

[Terraform 로컬 검사](../terraform/README.md#로컬-검사), [Controller와 Ingress 검사](../kubernetes/controller/README.md), [기존 차트 검증](../README.md#처음-시작하기)은 실제 배포 없이 실행할 수 있습니다.

### 인프라 CI

[Infrastructure CI](../.github/workflows/infra-ci.yml)는 `develop` 또는 `main` 대상 PR에서 변경 경로와 관계없이 `opened`, `synchronize`, `reopened`, `ready_for_review` 때 네 검사를 실행합니다. `edited` 때는 `changes.base`가 있어야 실행합니다. 다른 브랜치에서 두 대상 중 하나로 바꾸거나 `develop`과 `main` 사이에서 대상을 바꾸면 제목을 함께 수정해도 새 병합 기준으로 검증합니다.

새 커밋과 대상 변경은 같은 PR 번호의 실행 그룹을 사용해 이전 검증을 취소하고 새 검증을 시작합니다. 제목·본문만 수정한 경우에는 실행 ID별로 그룹을 분리하고 여섯 작업을 생략합니다. 이 편집은 진행 중인 검증을 취소하거나 대기 중인 검증을 교체하지 않습니다.

GitHub는 [생략한 작업도 필수 검사에서 성공으로 처리할 수 있습니다](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/control-jobs-with-conditions). 제목·본문 편집으로 생략하는 작업에는 `(metadata only)`를 붙입니다. 필수 검사 등록 시 아래의 실제 검증 이름만 검토하고, 등록 전에 같은 커밋에서 제목만 바꿔도 기존 검증의 실패나 대기 상태가 유지되는지 확인합니다.

| 필수 검사 등록 후보 | 검증 범위 | 제한 시간 |
| --- | --- | --- |
| `Terraform / Validation` | Terraform 1.17.3, AWS Provider 6.25.0으로 주소 계산·노드 접근 정책과 모듈 11개·환경 2개의 형식·초기화·검증·테스트와 Python 회귀 검사를 수행합니다. actionlint 1.7.12로 이 워크플로를, ShellCheck로 두 스크립트를 검사합니다. | 20분 |
| `Kubernetes / ALB Validation` | kubectl 1.36.1과 내장 Kustomize 5.8.1로 Controller 3.8.0과 두 Ingress를 렌더링합니다. Kubernetes OpenAPI와 cert-manager 1.22.0 CRD, 권한·웹훅·라우팅을 검사합니다. | 10분 |
| `GitOps / Validation` | 전체 Git 트리와 Application별 Kustomize 출력, Argo CD 3.6.7 CRD, 승인·승격·복구 회귀를 검사합니다. 필수 등록 여부는 별도 결정입니다. | 15분 |
| `Kafka / Outbox Validation` | EV-RNT-03 계약을 검사하고 PostgreSQL 16.16과 Kafka 4.4.0 컨테이너로 트랜잭션, ACK, 소비자 중단과 적체 해소, 브로커 재기동 및 재발행 후 중복 적립 여부를 확인합니다. | 10분 |
| `Monitoring / Zipkin Validation` | Python 증빙 검사와 격리 Docker 합성 추적·재기동 시험을 수행합니다. 매니페스트와 용량은 GitOps에서 검사합니다. | 10분 |
| `Monitoring / Prometheus Grafana Validation` | 렌더링과 권한, promtool, 지역별 합성 지표와 대시보드, Docker 중단·복원을 검증합니다. | 15분 |

여섯 작업은 Ubuntu 24.04 x64에서 독립적으로 실행하며 한 작업이 실패해도 나머지는 계속됩니다. 토큰 권한은 `contents: read`로 제한하고 체크아웃 후 인증 정보를 남기지 않습니다. AWS 자격 증명, 저장소 Secrets, OIDC 없이 `init -backend=false`와 모의 공급자, 클러스터 없는 로컬 렌더링을 사용합니다. Kafka 시험은 호스트 포트를 열지 않고 Compose 내부 네트워크에서 실행합니다. CI는 검증 결과만 제공합니다. 이미지 발행과 CD 배포, [승인 후 실환경 시험](#aws-사용-승인-후-확인할-항목)은 별도 절차입니다.

**실패 시 확인 순서**

1. PR의 **Checks**에서 최신 커밋과 실패한 단계를 확인합니다. 도구 설치 오류라면 공식 릴리스의 Linux AMD64 해시, 공급자 잠금 파일, [스키마 URL과 SHA-256](../scripts/alb_schema.py)을 대조합니다. 해시가 다르면 사용을 중단하고 출처와 버전을 재확인합니다.
2. 아래의 같은 스크립트로 재현합니다. 워크플로 변경 시 저장소 루트에서 `actionlint .github/workflows/infra-ci.yml`과 `shellcheck scripts/check-terraform.sh scripts/check-alb.sh scripts/check-gitops.sh scripts/check-kafka-outbox.sh scripts/fetch-argocd.sh scripts/fetch-vault.sh`도 실행합니다.
3. 수정 커밋을 Push하고 네 결과를 다시 확인합니다. 일시적인 다운로드 장애라면 복구 후 Actions에서 해당 실행의 **Re-run failed jobs**를 선택합니다.

### 코드 동결 전 로컬 검증

Python 3.11 이상과 Docker Compose v2 이상으로 `./scripts/check-kafka-outbox.sh --all`을 실행합니다. `--unit`은 Docker 없이 두 단계의 단위 시험만 수행합니다. [16차 연동](../scripts/kafka-outbox/README.md)은 반납 이력과 Outbox 연결, 대여별 잠금·도난 전환 정정, 실패 토픽 전달과 후속 소비를 검사합니다. [17차 장애 복구](../scripts/kafka-outbox/recovery.md)는 별도 프로젝트에서 같은 소비 그룹의 재가입, 파티션별 오프셋과 브로커 재기동 전후 데이터 보존을 검사합니다. CI의 실제 코드 검사 로그에서 두 단계의 실행과 정리 결과를 확인합니다.

깨끗한 작업 사본에서 원격 상태에 연결하지 않고 두 환경을 검사합니다. 공급자가 없을 때는 `./scripts/check-terraform.sh --no-provider`로 주소 계산, 노드 접근 정책과 Python 회귀 검사를 따로 실행할 수 있습니다. 초기화 시 공급자를 내려받거나 로컬 미러를 사용합니다. [Controller 검사 준비](../kubernetes/controller/README.md)에 따라 `ALB_SCHEMA_DIR`에 로컬 스키마 경로를 지정합니다.

```sh
./scripts/check-terraform.sh
./scripts/check-alb.sh
```

`controller/`와 `ingress/`는 독립적으로 렌더링합니다. 로컬 시험용 값이나 원본의 자리표시자를 배포하지 않습니다. 승인된 demo 출력으로 두 구성을 각각 검증하고, 애플리케이션 Service와 검증용 계약이 중복 배포되지 않게 합니다.

[GitOps 검사 준비](../argocd/README.md#로컬-검사) 후 전체와 개별 경로를 확인합니다. 서비스별 Application 경로만 렌더링하며 상위 디렉터리, 공통 base, AI 버전 파일과 독립 플랫폼 Zipkin·Prometheus·Grafana는 등록하지 않습니다.

```sh
./scripts/check-gitops.sh
kubectl kustomize kubernetes/common/gateway
kubectl kustomize kubernetes/overlays/seoul/rental-regional
kubectl kustomize kubernetes/overlays/daejeon/rental-regional
```

기존 경로는 PR 전후 출력과 소유권을 대조합니다. 신규 도입은 전체 경로와 Application 연결을 검사합니다. 누락·빈 출력·오류·무효 변경은 실패하고 단순 문서 변경에는 배포 차이를 요구하지 않습니다.

| 변경 대상 | 렌더링 결과 비교 |
| --- | --- |
| 공통 기본값과 지역별 설정 | 네임스페이스, 이미지, 노드 조건, Service 선택자와 포트를 대조합니다. 기본값 변경은 모든 참조 지역을 확인하고 지역별 변경은 대상 밖의 YAML이 같은지 확인합니다. |
| 서울 예측 모델만 교체 | 모의 시험에서는 `ai/versions.json`의 해당 경로만 검사합니다. 실제 AI 배포 연동 후에는 서울 예측 Deployment의 Pod 템플릿이 참조하는 S3 모델 경로가 지정한 새 버전으로 바뀌어야 합니다. 대전 예측·공용 추천 모델 경로와 모든 이미지, 다른 경로의 출력은 그대로여야 합니다. |
| Controller와 Ingress | 클러스터·리전·VPC와 전용 SG·서브넷을 대조하고 웹·API 경로와 우선순위, 대상 Service와 준비 상태 확인 경로를 검증합니다. |
| 모니터링 | `monitoring/`에서 Zipkin 수신·격리, 증빙 추출과 복구를 확인합니다. `metrics/`는 별도 플랫폼 승인 대상으로 검증합니다. |

### AWS 사용 승인 후 확인할 항목

- 대상 계정과 상태 저장 위치를 다시 확인하고 실행 계획의 생성·변경·삭제 범위를 검토합니다. 다른 계정에서 저장한 계획을 재사용하지 않습니다.
- `develop → main` PR의 전체 diff에서 미승인 변경을 확인합니다. 다른 지역의 미배포 변경이 섞이면 병합을 보류합니다.
- Argo CD의 승인 커밋·`Synced`·`Healthy`, 새 Pod의 `Ready`와 실행 버전을 확인합니다. 모델은 로드된 버전도 확인한 후 실제 응답을 검증합니다.
- 실패하면 [원인별 복구 절차](../README.md#장애가-발생하면)에 따라 대상 이미지 태그, 공통 설정, Gateway 경로 또는 모델 경로를 복원하고 다른 지역의 버전을 다시 대조합니다.

### 통합 시험과 일일 복원

[통합·부하 시험 기준](../README.md#통합부하-시험)에 따라 실제 요청 경로와 실행 상태를 확인합니다.

- **인증과 라우팅** — CloudFront부터 Gateway까지 인증 정보와 `X-Tenant-ID`의 전달 및 `/me/rental/...` 수신을 확인합니다. 관리자 웹과 운영진 API는 접속 IP가 바뀌어도 동일한 권한을 적용합니다. 일반 관리자의 운영진 API 호출과 허가받지 않은 타 지자체 데이터 접근은 거절합니다.
- **WAF와 단말** — 합의한 조건에서 정상 API는 통과하고 과도한 API 요청과 외부 `/api/device/*` 단건은 WAF에서 차단됩니다. 시뮬레이터는 외부 CloudFront를 거치지 않고 내부 Gateway로 통신해야 합니다.
- **지역별 재고** — 서울 대여·반납 전후 Station 조회에서 서울 수량이 변해도 대전의 같은 번호 대여소 수량은 유지되어야 합니다.
- **Gateway 장애** — 통합 시험은 중앙 워커 1대의 축소 구성입니다. 장애 시험 전 노드의 `topology.kubernetes.io/zone`과 Pod의 배치 노드를 대조합니다. 서로 다른 두 AZ마다 중앙 워커 1대 이상과 Gateway Pod 1개 이상이 각각 `Ready`일 때만 시작합니다(D-GWY-13). 같은 AZ에 두 Pod가 몰리면 시험을 보류합니다.
- **자원 복원** — 부하 해제 후 기본 워커 5대 복귀를 확인한 뒤 [시험일별 종료와 복원](../README.md#시험일별-종료와-복원)을 따릅니다. 시험 72시간 사이의 공백 489시간 동안 자원 유지 여부, Kafka 미처리 이벤트, Redis 세션·호출 제한 초기화 결과를 기록합니다.
