# 모두타 인프라

모두타는 여러 지자체의 공공자전거를 한곳에서 운영하는 플랫폼입니다. 이 저장소에서 시민 앱·재배치 기사 앱·관리자 웹을 지원할 AWS 인프라와 서비스별 배포 설정을 관리합니다.

**클라우드 아키텍처 v0.45 · [인프라 폴더 구조 v3](docs/infra-v3.md)**

| 상태 | 범위 |
| --- | --- |
| 현재 구현 | [서비스별 Kustomize와 Argo CD 배포·복구 검사](argocd/README.md), [Terraform 모듈과 로컬 검사](terraform/README.md), [GitHub OIDC 발행 권한 모듈](https://github.com/MoDuTa/infra/pull/18)(기본 비활성, 승인 키 없음), [AWS Load Balancer Controller](kubernetes/controller/README.md)와 [공유 내부 ALB용 Ingress](kubernetes/ingress/README.md)의 Kustomize 구성, GitHub Actions의 [인프라 CI](.github/workflows/infra-ci.yml), [PR 제목·대상 검사](.github/workflows/pr-rules.yml)와 [관리자 웹 Helm 차트 검증](.github/workflows/admin-web-helm.yml) |
| 확정된 배포 설계 | 서울·대전이 서울 리전의 EKS 하나를 공유합니다. [서비스 배포 목록](docs/service-inventory.md)의 백엔드 이미지 **19종**을 중앙 12개, 서울 7개, 대전 7개로 나눠 **26개 배포 단위**로 관리합니다. 내부 ALB에서 웹과 API를 구분하고 Gateway에서 중앙·지역 경로를 선택합니다. [배포 방식 결정 기록](docs/deployment-decision.md)에 주소·권한·지역 추가와 철거 기준을 정리했습니다. |
| 협의 중 | 배포 중단 요청·응답 형식과 현재 작업 대조 방법, NetworkPolicy 적용 시점, WAF 차단 임계치와 세부 탐지 조건, 시험 사이 자원 보존과 장애 시 단독 복구 절차 |
| 구현 예정 | CloudFront·WAF·VPC Origin, 승인 계정 ECR 발행, S3 모델 배포, Argo CD 설치와 EKS 실측·응답 수집 |

서울 리전의 [시험 계획](#비용-관리)은 **8일간 72시간**입니다. 월 730시간 유지하는 공통 자원을 포함한 공개 견적은 **세전 267.78 USD**입니다. 교육기관 AWS 사용 승인은 2027년 1월 12일 코드 동결과 별도로 관리합니다.

[처음 시작하기](#처음-시작하기) · [서비스 배포 목록](docs/service-inventory.md) · [배포 방식 결정 기록](docs/deployment-decision.md) · [외부 통신](#워크로드의-외부-통신) · [요청 경로](#요청이-서비스에-도달하는-과정) · [워크로드](#eks-워크로드-배치) · [폴더 구조](#폴더-구조) · [서울만 변경하기](#서울만-변경하기) · [배포 흐름](#서버와-ai-모델-배포) · [검증과 복구](#배포-확인과-복구) · [일정과 비용](#비용-관리)

## 처음 시작하기

[Vault 및 서비스별 Secret 운영 안내](docs/vault.md)에서 승인 전 설치 후보, [배포 단위별 공급표](docs/vault-matrix.md), 비밀값 교체·회수 기준을 확인합니다.

`develop` 또는 `main` 대상 PR을 열거나 다시 열 때, 새 커밋을 Push할 때, 리뷰 준비 상태로 전환할 때 [Infrastructure CI](docs/infra-v3.md#인프라-ci)가 Terraform, Kubernetes·ALB, GitOps, Kafka·Outbox 검사를 독립적으로 실행합니다. PR 대상을 `develop`이나 `main`으로 바꾸면 새 커밋 없이도 새 병합 기준으로 검증합니다.

같은 PR의 새 커밋이나 대상 변경은 이전 검증을 대체합니다. 제목·본문만 수정하면 네 검사를 생략하고 실행 중이거나 대기 중인 검증을 유지합니다. PR의 **Checks**에서 실제 검증 결과를 확인하세요.

Python 3.11 이상과 Docker Compose v2 이상을 준비하고 저장소 루트에서 `./scripts/check-kafka-outbox.sh --all`을 실행하면 [반납 이벤트와 Outbox 연동](scripts/kafka-outbox/README.md) 및 [소비 지연과 브로커 장애 복구](scripts/kafka-outbox/recovery.md)를 CI와 같은 순서로 검사합니다. Docker 없이 단위 시험만 실행하려면 `--unit`을 사용합니다.

[관리자 전환과 시험 데이터 초기화](tests/tenant-data/README.md)에서는 같은 브라우저로 서울·대전 업무 화면과 응답을 대조합니다. 관리자와 Station 시험은 각각 전용 환경에서 데이터를 세 번 복원합니다. Docker 없이 판정 기준만 검사하려면 `tests/tenant-data/run.sh --unit`을 실행합니다.

[Terraform 로컬 검사](terraform/README.md#로컬-검사)는 저장소 루트에서 `./scripts/check-terraform.sh`로 실행합니다. [Controller 및 Ingress 검사](kubernetes/controller/README.md)는 도구를 준비하고 `ALB_SCHEMA_DIR`에 로컬 스키마 경로를 지정한 뒤 `./scripts/check-alb.sh`로 실행합니다. [GitOps 검사 준비](argocd/README.md#로컬-검사)를 마친 뒤 `./scripts/check-gitops.sh`로 전체 서비스의 변경 범위와 복구 절차를 검사합니다. 관리자 웹 차트의 문법과 렌더링은 아래 명령으로 검사합니다. 이 검사들은 AWS 계정이나 Kubernetes 클러스터에 접속하지 않습니다.

```sh
helm lint --strict charts/admin-web
helm template admin-web charts/admin-web
```

`charts/admin-web/**` 또는 해당 검사 워크플로가 바뀐 PR에서만 Helm 검사가 실행됩니다. 이미지 태그 변경과 ClusterIP Service의 80번 포트에서 컨테이너 3000번 포트로의 연결을 확인합니다. Helm은 기존 차트 검증용이며 서비스 배포에는 Kustomize를 사용합니다.

| 단계 | 작업 범위와 확인 기준 |
| --- | --- |
| 사용 승인 전 | AWS 접속·자원 생성·배포를 보류합니다. Terraform 코드 작성·로컬 정적 검증과 모의 시험, Kubernetes YAML 렌더링 비교, 배포 자동화 설정 준비까지 진행합니다. |
| 동결 전 조기 사용 계획 | 2026년 12월 29일과 2027년 1월 6일은 별도 승인을 받은 경우에만 해당 계정·시간·자원 범위 안에서 구축·통합 시험을 진행합니다. |
| 2027년 1월 12일 코드 동결 | 서비스·인프라 커밋과 검증된 모델 버전을 고정하고 부트캠프 AWS의 승인 범위, 권한, 할당량을 확인합니다. |
| 동결과 승인 후 | 승인된 환경에서 해당 계정의 실행 계획을 새로 검토하고 네트워크·EKS·데이터 계층 구축, 배포, 통합·부하·복구 시험 순으로 진행합니다. |

서울·대전은 서비스 대상 지자체입니다. **팀원 개인 AWS 프리티어 계정은 사용하지 않습니다.** 계정·리전·Terraform 상태 설정은 [환경별로 분리](terraform/README.md#환경별-네트워크와-활성화)합니다.

- **sandbox**는 시드니(`ap-southeast-2`) 설정으로 로컬 정적 검사와 `mock_provider` 테스트만 실행합니다. 계정 발급·연결, S3 백엔드 구축, AWS 자원 생성과 배포는 하지 않습니다. [운영 방침과 코드상 제약](terraform/README.md#sandbox-검증-경계)을 구분합니다.
- **demo**만 교육기관의 AWS 사용 승인 후 서울(`ap-northeast-2`)에서 구축·통합·부하·복구 시험을 진행합니다. 두 환경의 IAM·EKS·ECR·모델 S3·RDS·Redis·Kafka와 demo의 `alb_controller`와 `github_ecr_publisher`는 기본 비활성입니다.

[정적 검사와 배포 전 검증 방법](docs/infra-v3.md#구현-후-검증)은 별도로 정리했습니다.

### 워크로드의 외부 통신

[네트워크 모듈](terraform/modules/network/README.md)은 환경마다 VPC 1개에 가용 영역(AZ) 2개를 사용합니다. 각 AZ에 퍼블릭·워크로드·데이터 서브넷을 하나씩 둡니다.

| 환경 | NAT Gateway | 탄력적 IP(EIP) | 라우팅 테이블(퍼블릭 / 워크로드 / 데이터) | S3 Gateway Endpoint |
| --- | ---: | ---: | --- | ---: |
| sandbox | 0 | 0 | 3개 (1 / 1 / 1) | 0 |
| demo | 2 | 2 | 4개 (1 / 2 / 1) | 1 |

- **인터넷** — demo의 `workload-0`과 `workload-1`은 각각 `public-0`과 `public-1`에 있는 [같은 AZ의 NAT](https://docs.aws.amazon.com/vpc/latest/userguide/nat-gateway-basics.html)를 거쳐 인터넷 게이트웨이로 나갑니다. 다른 AZ의 NAT로 자동 전환하지 않습니다. 두 환경 모두 데이터 서브넷에는 인터넷 기본 경로가 없습니다.
- **S3** — demo의 두 워크로드 라우팅 테이블만 [S3 Gateway Endpoint](https://docs.aws.amazon.com/vpc/latest/privatelink/vpc-endpoints-s3.html) 하나를 공유합니다. 서울 리전의 AI 모델과 [ECR 이미지 레이어](https://docs.aws.amazon.com/AmazonECR/latest/userguide/vpc-endpoints.html)는 S3에서 NAT를 거치지 않고 받습니다. ECR 인증·API·매니페스트 조회, GitHub·Argo CD의 Git 조회, 외부 API 호출은 NAT를 사용합니다. 기존 IAM·버킷 정책과 보안 그룹의 허용 범위는 유지합니다.

## 요청이 서비스에 도달하는 과정

아래는 v0.45의 `demo` 요청 경로 설계입니다. **실선은 요청이 이동하는 경로**, 점선은 설정을 적용하는 관계입니다. Controller 설치 구성과 Ingress는 로컬에서 검증합니다. 실제 ALB 생성·통신 시험은 승인 대기이며 CloudFront·WAF·VPC Origin 구현은 후속 작업입니다.

```mermaid
flowchart TD
    USER["시민 앱 · 재배치 기사 앱<br/>관리자 웹"] -->|HTTPS| CF["CloudFront"]
    WAF["AWS WAF · 규칙 2개<br/>API 과다 요청 차단<br/>외부 /api/device/* 차단 예정"] -.->|"Web ACL 연결"| CF
    CF -->|"허용된 외부 요청"| VO["VPC Origin"]
    VO --> ALB["내부 ALB 1개"]
    ING["공통 Ingress"] -.-> CTL["AWS Load Balancer Controller"]
    CTL -.->|"규칙 반영"| ALB
    ALB -->|"기본 /"| WEB["Next.js 관리자 웹 · SSR"]
    ALB -->|"/api 유지"| GW["Spring Cloud Gateway<br/>외부 /api 한 번 제거"]
    WEB -->|"SSR 데이터 조회"| GW
    SIM["중앙 simulator"] -->|"내부 /device/*"| GW
    GW -->|"공통 API"| COMMON["중앙 서비스"]
    GW -->|"지역 API 예시"| SEOUL["서울 서비스"]
    GW -->|"지역 API 예시"| DAEJEON["대전 서비스"]
```

중앙 `simulator`가 단말·비콘·PG를 대신합니다. 내부 단말 메시지는 CloudFront와 ALB를 거치지 않고 `gateway.central:8080`의 `/device/*`로 직접 보냅니다. Gateway는 자전거 식별번호 앞 세 자리로 지역 Rental을 선택합니다. 외부 `/api/device/*`는 WAF 차단 대상이며, 현재 Ingress에서는 이 경로도 API 요청으로 분류합니다. 관리자 웹과 `/api/ops/*`의 접근은 [계정과 역할, 소속 및 데이터 범위](#관리자와-단말-접근-정책)로 판단합니다.

### 내부 ALB 하나를 공유하는 기준

- **소유권** — [Terraform](terraform/modules/alb-controller/README.md)은 demo에서 전용 IAM 역할을 생성하거나 재사용하고 Pod Identity 연결, SG를 관리합니다. Controller가 두 사설 워크로드 서브넷에 내부 ALB 1개와 리스너·대상 그룹을 관리합니다. 전용 ALB SG의 수신은 기본 차단입니다.
- **외부 진입 계획** — CloudFront가 [VPC 오리진](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/private-content-vpc-origins.html)을 통해 내부 ALB에 요청을 전달합니다. AWS API Gateway와 VPC Link는 이 경로에서 제외합니다.
- **웹과 API 구분** — 두 Ingress는 각각 대상 Service와 같은 네임스페이스에 두고 같은 [IngressGroup](https://kubernetes-sigs.github.io/aws-load-balancer-controller/latest/guide/ingress/annotations/#ingressgroup)과 `internal` 스킴을 사용합니다. HTTP 80 리스너에서 `group.order`가 `10`인 `/api`의 `Prefix` 규칙을 먼저 평가하고 나머지 요청은 `900`인 `/` 규칙으로 Next.js에 보냅니다. `/apiary`와 `/apix`는 웹 요청입니다. 그룹의 규칙을 변경할 권한은 신뢰하는 배포 주체로 제한합니다.
- **[대상 Service](kubernetes/ingress/README.md)** — `central/gateway:8080`과 제안값 `central/admin-web:80`을 ClusterIP로 연결합니다. ALB는 Service가 선택한 Pod IP의 8080·3000번 포트로 직접 요청합니다. 운영 Service와 Deployment는 애플리케이션 배포 단계에서 준비합니다.
- **화면 렌더링** — Next.js가 서버에서 화면을 렌더링(SSR)하고 필요한 데이터도 Gateway를 통해 조회합니다. 별도 SSR 서버나 두 번째 ALB를 두지 않습니다.

### Gateway와 대여 요청

1. 로그인한 시민이 `POST /api/me/rental/rent-tickets`로 대여를 요청합니다(RT-GWY-01). 대상이 서울이고 등록 번호가 `001`이라면 `X-Tenant-ID: 001` 헤더를 보냅니다.
2. CloudFront는 인증이 필요한 응답을 캐시하지 않고 [인증 헤더 `Authorization`](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/add-origin-custom-headers.html)와 `X-Tenant-ID`를 원본에 전달합니다. 내부 ALB는 `/api`를 유지합니다. 중앙 워커의 Spring Cloud Gateway만 선두 `/api`를 한 번 제거해 `/me/rental/rent-tickets`로 전달합니다.
3. Gateway는 인증·인가, 활성 세션과 호출 한도를 확인합니다. `X-Tenant-ID`는 대상 지역을 가리킵니다. 이 값만으로 접근 권한을 부여하지 않습니다. 경로에 따라 계정의 소속·역할 또는 경로에 담긴 번호를 대조합니다. 외부에서 보낸 내부용 권한 헤더는 제거하고 검증된 정보만 전달합니다. 업무 서비스도 대상 데이터의 접근 권한을 확인합니다.
4. Gateway는 공통 API를 중앙으로, 지역 API를 지자체와 업무에 맞는 서비스로 전달합니다. 서울 Rental은 중앙 Rental을 통해 전국 중복 대여 여부를 확인하고, 이미 대여 중이면 추가 대여를 거절합니다. 이용권 사용과 미납 청구는 Billing, 결제 승인·취소·환불은 Payment가 맡습니다.

[경로별 검증 예시](docs/deployment-decision.md#2-공통-주소에서-지역을-고르는-방법)에서 중앙 조회와 지역 전달, 다른 지자체 관리자의 요청 거절 기준을 확인할 수 있습니다. DB 가용 연결은 [두 지역 기준 300개로 시작](https://github.com/MoDuTa/backend/blob/2c4172e85b7417dbe24dad88f77c0f38f884544e/docs/%EA%B2%B0%EC%A0%95_%EA%B8%B0%EB%A1%9D.md#L380-L386)하며 실제 사용량은 통합 시험에서 확인합니다.

### 관리자와 단말 접근 정책

**일반 관리자 웹과 플랫폼 운영진 전용 `/api/ops/*` 모두 고정 IP나 허용 IP 대역으로 접근을 제한하지 않습니다.** VPN 접속도 전제하지 않습니다. 서버는 계정을 인증한 뒤 역할과 소속 지자체를 대조하고 대상 데이터에 대한 접근 권한을 검증합니다.

| 대상 | 확정된 접근 기준 |
| --- | --- |
| 지자체·행정안전부 관리자 | 지자체 관리자는 소속과 관할을 대조합니다. 중앙 관리자는 해당 역할에 허용된 업무와 데이터만 다룹니다. |
| 플랫폼 운영진 | `/api/ops/*`는 운영진 역할과 해당 작업의 권한을 모두 요구합니다. 일반 관리자 권한만으로 호출할 수 없습니다. 목업의 `/platform`과 이전 화면 경로 `/ops`는 API 경로와 구분합니다. |
| 단말·시뮬레이터 | 실물 단말 도입 전까지 WAF에서 외부 `/api/device/*`를 차단할 계획입니다. 중앙 simulator는 CloudFront·ALB를 거치지 않고 내부 Gateway의 `/device/*`로 직접 통신합니다. |

**후속 AWS WAF 구현**에서는 Gateway가 `/api`를 제거하기 전의 외부 요청에 두 규칙을 적용할 계획입니다.

- **Rate-based Rule**로 과도한 API 요청을 차단합니다. 차단 임계치, 집계 기준·시간과 세부 탐지 조건은 추후 확정합니다.
- **URI Path**를 검사해 외부 `/api/device/*` 접근을 차단합니다. 요청량이 적어도 적용합니다.

[공개 견적](#공통-인프라)은 Web ACL 1개, 규칙 2개, 월 요청 120만 건 기준으로 WAF **7.72 USD**를 유지합니다. [백엔드 D-GWY-15·16](https://github.com/MoDuTa/backend/blob/ec47a83aa193681d51d4e9c44f9b207f2d3bdb19/docs/gateway/Gateway_기능명세서.md#L422-L425)도 내부 단말 통신과 운영진 IP 제한 미적용을 명시합니다. 외부 단말 차단은 구현 후 검증하며 내부 시뮬레이터 경로는 유지합니다.

## EKS 워크로드 배치

[백엔드 이미지 19종](docs/service-inventory.md)은 중앙 공용 12종과 지역별 7종입니다. Gateway와 simulator는 중앙 12종에 포함합니다. 관리자 웹, 모바일 앱, AI 추론 서버는 집계에서 제외합니다. **중앙 12 + 서울 7 + 대전 7 = 26개 배포 단위**이며 Pod 복제본과 아래 노드 수는 별도로 산정합니다.

백엔드 Service와 컨테이너는 모두 `8080`을 사용합니다. 중앙은 `central`, 각 지역은 `region-{번호}`에 배치합니다. 예를 들어 `rental-central`과 `rental-regional`은 이미지가 달라도 Service 이름은 모두 `rental`입니다. 중앙은 `rental.central:8080`, 서울은 `rental.region-001:8080`, 대전은 `rental.region-002:8080`으로 구분합니다.

서울과 대전 간 직접 호출은 양방향으로 차단합니다. 지역 서비스는 자기 지역과 중앙에 업무상 필요한 호출만 보냅니다. 중앙 Gateway와 중앙 Rental 등에서 각 지역으로 보내는 필수 호출은 허용합니다. NetworkPolicy 적용 시점은 협의 중입니다.

| 노드 그룹 | 담당 업무 | 통합 시험 | 부하 시험 상한 |
| --- | --- | ---: | ---: |
| 중앙 | Spring Cloud Gateway, 관리자 웹, Account, Tenant, 중앙 Rental, Billing, Payment, 정책·정산·마일리지·알림·통계·시뮬레이터 | 1대 | 2대 |
| 서울 | 서울 Rental(대여·반납), Station, Bike, Field-ops, Report, Integration, Prediction | 1대 | 2대 |
| 대전 | 대전 Rental(대여·반납), Station, Bike, Field-ops, Report, Integration, Prediction | 1대 | 2대 |
| AI | 서울·대전 수요 예측과 공용 마일리지 추천용 추론 서버 | 1대 | 2대 |
| 플랫폼 | AWS Load Balancer Controller, Argo CD, Prometheus, Grafana, Cluster Autoscaler | 1대 | 2대 |
| **EKS 워커 합계** | **5개 노드 그룹** | **5대** | **10대** |

[Kafka 전용 EC2](terraform/modules/kafka/) 1대는 EKS 워커와 자동 확장 대상에서 제외합니다. 따라서 EC2 합계는 **통합 6대, 부하 최대 11대**입니다. 워커 5개 그룹의 기본 최소·초기 희망 수량은 각각 1대, 최대 수량은 2대입니다.

HPA는 서비스 부하에 따라 Pod 복제본 수를 조절합니다. Cluster Autoscaler는 자원 부족으로 배치할 수 없는 Pod와 노드 그룹의 한도를 고려해 워커 수를 조절합니다.

[Gateway 지역 설정](docs/gateway-regions.md)은 현재 미배포 상태입니다. 지자체 등록과 정리 중에는 `ACTIVE`, 인수 전환과 검증 단계에는 `BLOCKED`, 철거 완료 후에는 `REMOVED`로 번호를 남깁니다. 두 Gateway의 설정과 요청 처리 결과를 개별 검증합니다. 한 대만 검증했다면 개통·철거 조건을 충족하지 못합니다.

**Gateway 장애 시험 시작 조건** — D-GWY-13의 기본 배치는 AZ별 Gateway 1개입니다. 통합 시험은 중앙 워커 1대인 축소 구성입니다. 부하 시험에서 중앙 워커가 2대로 늘어나면 노드의 `topology.kubernetes.io/zone`과 각 Pod가 배치된 노드를 대조합니다. **서로 다른 두 AZ에 각각 중앙 워커 1대 이상과 Gateway Pod 1개 이상이 모두 `Ready`**여야 장애를 주입합니다. 두 Pod가 같은 AZ에 있거나 어느 한쪽이 준비되지 않았으면 시험을 보류하고 미실시로 기록합니다.

### 데이터와 이벤트

- **[데이터 계층](terraform/README.md#데이터-계층-활성화)** — 두 환경에서 RDS와 Redis는 기본 비활성입니다. demo 사용 승인 후 서로 다른 두 AZ의 데이터 전용 서브넷에 연결합니다. 기존 서비스별 전용 SG는 개별 승인합니다.
- **[노드 그룹별 접근](terraform/modules/node-access/)** — 두 환경 모두 `node_data_access = {}`로 시작합니다. 중앙·서울·대전은 명시한 그룹과 목적지에만 전용 SG로 접근할 수 있습니다. AI·플랫폼과 클러스터 공용 SG는 허용 대상에서 제외합니다. 실제 서비스별 권한은 협의 중이며, 같은 워커의 Pod는 별도의 NetworkPolicy와 서비스 인증으로 구분해야 합니다.
- **[공유 Kafka](terraform/README.md#kafka-활성화)** — 중앙·서울·대전이 워크로드 사설 서브넷의 EC2 한 대를 공유합니다. TCP 9092 수신은 승인한 서비스 또는 노드 그룹의 전용 SG로 제한합니다. EC2·암호화 gp3 기반과 모의 검사를 구현했습니다. 단일 KRaft 브로커의 설치·인증·[복구 시험](terraform/modules/kafka/README.md#장애와-재처리-시험)은 AWS 승인 후 진행합니다.
- **반납과 적립** — 반납 이력과 발행 대기 이벤트(Outbox)를 PostgreSQL의 한 트랜잭션에 저장합니다. Kafka 장애 중에는 반납 후 적립이 대기할 수 있습니다. [로컬 시험](scripts/kafka-outbox/README.md)에서는 서울·대전의 반납 입력과 중앙 적립을 모의 처리하고, `eventId`로 최초 이력과 발행·수신을 추적합니다. 대여별 최초 종료·정정 기록으로 중복 적립을 막고, 잘못된 지역 이벤트를 실패 토픽으로 보낸 뒤 같은 파티션의 후속 정상 처리까지 확인합니다.
- **[로컬 장애 복구](scripts/kafka-outbox/recovery.md)** — 소비가 멈추면 이미 발행한 메시지가 Kafka에 쌓입니다. 공유 브로커가 멈추면 두 지역의 신규 발행이 Outbox에서 대기합니다. 복구 후 여섯 파티션의 소비 지연, 미발행 건수와 대여별 모의 적립 결과를 함께 확인합니다.
- **대여소 재고** — Station이 Rental의 `EV-RNT-05` 이벤트를 받아 지자체·대여소별 수량을 저장합니다(F-STN-06). 같은 대여소의 이전 차수 이벤트가 최신 수량을 덮어쓰지 않도록 합니다.
- **Redis** — 로그인 세션과 요청 한도를 관리합니다. [F-TNT-13·D-TNT-14 정정](https://github.com/MoDuTa/infra/pull/8#discussion_r4974019358)에 따라 Tenant만 지자체 상태를 갱신하고 지도 조회에서 참고합니다. 대여와 이용권 구매는 각각 Rental과 Billing의 DB 사본으로 판단합니다. 일반 지도·검색 응답은 저장하지 않습니다.

## 폴더 구조

[폴더 구조 v3와 파일별 역할](docs/infra-v3.md)에서 변경 예시와 검증 기준을 확인할 수 있습니다. 아래 구조에는 구현 예정 경로도 포함됩니다.

| 경로 | 역할 |
| --- | --- |
| `terraform/bootstrap/`, `terraform/environments/{sandbox,demo}/` | 상태 저장소 준비, 환경별 모듈 연결 및 계정 분리 |
| `terraform/modules/` | 네트워크, 권한, EKS, Controller 연동, 데이터 저장소, Kafka 전용 EC2와 이미지·모델 저장소 |
| `kubernetes/controller/`, `kubernetes/ingress/` | Controller 설치 설정과 내부 ALB의 API·웹 경로 규칙 |
| `kubernetes/common/` | 중앙 서비스·Next.js·Spring Cloud Gateway 배포와 Service 구성 |
| `kubernetes/base/{rental-regional,station}/` | 지역별로 재사용할 Deployment와 Service 기본값 |
| `kubernetes/overlays/{seoul,daejeon}/` | 지역별 서비스 선택, 네임스페이스, 워커 조건과 이미지 태그 |
| `kubernetes/ai/`, `kubernetes/monitoring/` | 모델 버전 경로와 [Zipkin 분산 추적·시험 증빙](docs/monitoring-zipkin.md) |
| `kubernetes/metrics/` | [Prometheus·Grafana 운영 절차와 지역별 대시보드](docs/monitoring-prometheus-grafana.md) · [Kafka·Outbox 모니터링과 장애 대응](docs/monitoring-kafka-outbox.md) |
| `argocd/apps/`, `scripts/` | Git 경로와 배포 대상 연결, 배포 후 응답 확인 |
| [docs/service-inventory.md](docs/service-inventory.md) | 서비스별 이미지·담당자·시연 범위와 이벤트 발행·수신 담당 |
| [docs/deployment-decision.md](docs/deployment-decision.md) | 요청 경로, 지자체 배포·중단·철거 절차와 인수 시험 기준 |

## 지자체별 배포

애플리케이션 배포 설정은 중앙 공용 `kubernetes/common/`과 지역 공통 `kubernetes/base/`로 나눕니다. 서울과 대전은 같은 지역 이미지를 쓰되 각자 버전을 선택합니다. Kustomize 폴더 `overlays/seoul/`과 `overlays/daejeon/`에는 각각 `region-001`과 `region-002` 네임스페이스를 지정합니다. 번호는 예시이며 적용 전에 실제 등록 번호와 대조합니다.

### 지자체 추가와 철거

[배포 방식 결정 기록](docs/deployment-decision.md#3-표준-지자체-한-곳을-추가할-때)에 따른 구현 기준입니다.

1. **등록과 배포 요청** — Tenant가 `EV-TNT-06`으로 배포를 요청합니다. 인프라는 지역 7종과 전용 DB 스키마·계정, 토픽·권한, 워커 용량과 배포 설정을 준비합니다.
2. **중앙 연동** — 중앙 소비자 7종(billing, mileage, notification, simulator, statistics, tenant, 중앙 rental)의 `MODUTA_TENANTS`와 Gateway의 [지역별 상태](docs/gateway-regions.md)를 각각 심사합니다. 서비스 주소는 Gateway가 생성합니다. 기존 구독과 경로를 유지하며 변경한 서비스를 순차 재기동합니다. Gateway도 한 대씩 재기동합니다.
3. **검증과 회신** — 지역 7종의 기동·DB 연결과 두 Gateway 각각의 신규·기존 경로 및 권한 검사를 거쳐 인프라가 `EV-INF-01`로 결과를 회신합니다. Tenant가 현재 작업과 대조합니다. 시민 이용은 계정·정책·자산 등 활성화 조건을 별도로 확인한 후 시작합니다.

| 상황 | 처리 범위 |
| --- | --- |
| 배포 중단 | Tenant가 기존 `tenantId`와 배포 `jobId`를 지정해 별도로 요청합니다. 해당 작업만 중단하고, 이미 완료했다면 실제 상태를 회신합니다. 중단 요청으로 자원을 삭제하지 않습니다. |
| 철거 | 보존·이관 검증 후 [중앙 Rental에 먼저 기록하고 두 Gateway를 순차 전환·검증](docs/deployment-decision.md#철거-전-조회-전환과-검증)합니다. Tenant가 `EV-TNT-06`으로 요청하면 인프라는 해당 지역 재배포를 막고 증빙을 재확인합니다. 전체 탈퇴 시 [철거 대기 중 중앙 경로 복구](docs/gateway-regions.md#철거-대기-중-중앙-경로-복구)와 재차단만 각각 별도 승인합니다. 해당 지역 서비스와 전용 스키마만 철거하고 `EV-INF-01`로 결과를 회신합니다. |
| 재배포와 결과 재전송 | 장애 조치 후 실제 재배포는 Tenant가 새 `jobId`로 요청합니다. 통지만 실패했다면 인프라가 기존 `jobId`로 결과만 다시 보냅니다. |

중단·철거가 먼저 접수되면 뒤늦게 도착한 배포 요청과 실행 중인 작업을 다시 확인합니다. GitOps 자동 동기화로도 해당 자원이 재생성되지 않아야 합니다. 처리 기록은 지역 철거와 서버 재시작 후에도 보존합니다. [저장·동시성 제어 방안과 인수 시험](docs/deployment-decision.md#5-요청-순서가-바뀌어도-이전-배포를-막는-기준)은 구현 제안입니다. 12월 29일까지 합의한 [인프라 발신자](docs/vault-infra.md), [두 GET과 Gateway 증빙](docs/tenant-checks.md), [Kafka 업무 이벤트 8종과 전체 토픽 48개](docs/tenant-topics.md)를 모의 검증합니다. 배포 작업과 Gateway 검증 Job을 분리했습니다. 실제 통신·운영 권한은 비활성 상태입니다.

### 서울만 변경하기

[서울 Rental](kubernetes/overlays/seoul/rental-regional/kustomization.yaml)만 갱신할 때는 `image:seoul/rental-regional`을 선택합니다. [발행 기록](argocd/releases.json)과 이 경로의 이미지를 함께 검토합니다. 발행 저장소, 대상, 전체 커밋 SHA와 digest를 대조한 뒤 승인된 URI에 `:SHA@sha256:…`를 붙입니다. 같은 [공통 설정](kubernetes/base/rental-regional/)을 쓰는 대전은 기존 버전을 유지합니다.

기본 경로는 Service만 포함합니다. [Argo CD 등록과 승격](argocd/README.md)은 별도 승인 후 진행합니다. 로컬에서는 [복구 모의 시험](argocd/README.md#복구-모의-시험)으로 실패한 서울 버전만 복원하고 대전·중앙이 유지되는지 확인할 수 있습니다.

| 변경 | PR에서 확인할 범위 |
| --- | --- |
| 서울 Rental 이미지 | 서울 Rental 이미지만 바뀌고 대전·중앙의 최종 YAML과 이미지가 동일한지 비교합니다. |
| 공통 `base/rental-regional/runtime/pods.yaml`의 종료 유예 시간 | 기본값을 쓰는 모든 지역에 반영되고 지역별 재정의 값은 유지되는지 확인합니다. |
| 신규 지자체 | 지역 7종과 DB·권한, overlay, Argo CD Application, 워커 용량, 중앙 구독과 두 Gateway의 경로를 [추가 절차](#지자체-추가와-철거)에 따라 확인합니다. |

## 서버와 AI 모델 배포

[서비스별 Private ECR과 AI 모델 전용 S3](terraform/README.md#이미지와-모델-저장소-활성화)의 Terraform 코드와 모의 검사를 구현했습니다. 두 저장소는 EKS와 독립적으로 선택할 수 있습니다. S3 모델 버킷은 Terraform 상태 버킷과 분리합니다. 승인 전에는 실제 저장소를 생성하지 않습니다.

서울 demo의 [GitHub OIDC 발행 역할](terraform/modules/github-oidc-ecr/)은 `github_ecr_publisher`의 기본값이 `null`이어서 비활성 상태입니다. [저장소별 승인표](terraform/environments/demo/github-ecr-approvals/outputs.tf)는 backend 중앙 12종과 지역 7종, admin-web 1종을 구분합니다. 운영 승인 후에도 각 저장소의 보호된 `main`에서 실제 요청한 키에만 전용 역할을 사용합니다. `prediction`은 backend의 지역 서비스이며 운영 이미지가 미확정인 AI 추론 서버는 발행 대상에서 제외합니다. 실제 역할 구성과 AWS 허용·거부 시험은 승인 대기입니다.

세 서비스 저장소의 Docker 빌드와 ECR 발행 절차 및 인프라의 승격·복구 패치 생성을 구현했습니다. 아래는 승인 후의 흐름입니다. 서비스 저장소의 발행 설정과 운영 Application 등록은 비활성 상태입니다. **서버 이미지**와 **AI 모델**은 각각 버전을 관리합니다. 두 배포 모두 `infra/main`에서 승인한 설정을 기준으로 합니다.

```mermaid
flowchart TD
    MAIN["서비스 main 병합"] --> CI["GitHub Actions<br/>검사 · 이미지 빌드"]
    CI --> ECR["ECR · 커밋 SHA 태그"]
    LOCAL["로컬 모델 학습 · 검증"] --> UP["GitHub Actions<br/>검증 모델 업로드"]
    UP --> S3["S3 · 버전별 모델 경로"]
    ECR -->|"발행 검증과 변경 승인"| PR["infra 작업 PR"]
    S3 -->|"모델 경로 변경"| PR
    PR -->|"Squash Merge"| DEV["infra/develop"]
    DEV -->|"별도 승인 PR · Merge Commit"| PROD["infra/main"]
    PROD --> ARGO["Argo CD"]
    ARGO -->|"승인된 설정 동기화"| EKS["EKS"]
```

1. **서버 코드 변경** — 서비스 저장소의 `main` 병합 후 GitHub Actions가 검사와 Docker 이미지 빌드를 수행합니다. 발행이 승인된 경우 전체 SHA를 태그로 사용합니다. ECR의 digest와 전체 요청 성공을 확인하고 별도 승인된 서비스의 인프라 변경을 PR로 검토합니다. 시민·기사 앱 자체의 배포는 각 앱 저장소에서 담당합니다.
2. **모델만 변경(계획)** — AI팀이 로컬에서 학습·검증하고 MLflow로 실험을 기록합니다. 검증된 모델만 S3에 올립니다. 예를 들어 `kubernetes/ai/`에서 서울 모델 경로를 `models/seoul/v3/`로 바꾸면 이미지 재빌드 없이 서울 예측 서비스만 갱신합니다. 대전 모델과 공용 추천 모델, 학습 데이터와 실험 기록은 변경 대상에서 제외합니다. [배포 경로별 렌더링 비교](docs/infra-v3.md#코드-동결-전-로컬-검증)로 서울 모델 경로가 실제로 바뀌는지 확인합니다.
3. **배포 승인** — `infra/develop`에서 만든 작업 브랜치를 작성자 외 1명 이상 승인, 필수 검사 통과, 리뷰 대화 해결 후 Squash Merge합니다. 별도 `develop → main` PR에서 **전체 diff**를 확인하고 Merge Commit으로 반영합니다.
4. **실행** — Argo CD가 `infra/main`의 설정을 EKS에 동기화합니다. 워커가 ECR에서 지정한 이미지를 받고, AI 서비스는 지정된 S3 모델을 읽습니다. Terraform 자원 변경은 해당 계정에서 실행 계획과 적용 결과를 별도로 검토합니다.

## 배포 확인과 복구

### 배포 완료 기준

- [ ] Argo CD가 승인된 `infra/main` 커밋과 일치하고 동기화 상태가 `Synced`, 리소스 상태가 `Healthy`입니다.
- [ ] 대상 Deployment의 롤아웃이 끝나고 **새 버전**의 Pod가 목표 수만큼 `Ready`입니다. 지정된 워커에서 실행되고 분산 시험에서는 두 AZ에 배치됩니다.
- [ ] 실제 실행 이미지의 digest가 승인한 전체 SHA 태그의 digest와 일치합니다. 모델 교체 시에는 서비스가 읽은 S3 모델 버전과 예측·추천 결과를 별도로 확인합니다.
- [ ] 관리자 웹과 중앙·지역 API가 정상 응답하고 변경하지 않은 지역의 이미지와 모델 버전은 유지됩니다.

기존 Pod가 응답하면 API 호출만으로 새 버전의 장애를 놓칠 수 있습니다. [판정 도구](argocd/README.md#판정과-복구)는 새 ReplicaSet과 각 Pod의 digest·응답, 두 Gateway와 양쪽 지역의 관측 결과를 함께 확인합니다. 실제 응답 수집과 장애 주입은 승인 후 진행합니다.

### 통합·부하 시험

| 시나리오 | 통과 기준 |
| --- | --- |
| 진입 경로와 SSR | 두 Ingress가 같은 내부 ALB를 사용합니다. 웹은 Next.js로, API와 SSR 데이터 조회는 Gateway로 전달됩니다. |
| 시민 대여 요청 | `/api/me/rental/rent-tickets`의 인증 정보와 `X-Tenant-ID: 001`이 CloudFront → VPC Origin → ALB → Gateway까지 전달됩니다. ALB에서 유지한 `/api`가 한 번만 제거되어 서울 Rental이 `/me/rental/rent-tickets`를 받습니다. 인증 원문은 기록하지 않습니다. |
| 관리자 웹과 운영진 API | 같은 권한이면 접속 IP가 달라도 정상 요청의 인가 결과가 같습니다. 지자체 헤더만 바꿔도 권한 범위는 넓어지지 않습니다. 미인증 요청, 일반 관리자의 `/api/ops/*` 호출, 서울 전용 관리자의 대전 데이터 접근 및 허용 범위 밖의 작업은 거절합니다. 운영진도 허용된 작업만 성공합니다. |
| WAF 요청 제한 | 확정할 임계치와 집계 조건에 맞춰 정상 API 요청은 통과하고 과도한 API 요청은 WAF에서 차단되는지 확인합니다. Gateway 자체 호출 제한과 구분합니다. |
| 단말 경로 (WAF 구현 후) | 외부 `/api/device/*` 단건도 WAF에서 차단되어 ALB에 도달하지 않습니다. 내부 simulator가 CloudFront와 ALB를 거치지 않고 Gateway의 `/device/*`로 보낸 메시지는 해당 지역 Rental이 수신합니다. |
| 지자체 추가·철거 | 두 Gateway 각각에서 추가 시 신규·기존 경로와 권한을, 철거 시 이전 번호의 [유형별 중앙 처리 결과](docs/gateway-regions.md#검증-유형과-실패-시-판단)·지역 요청 차단(`410`)과 다른 지역의 정상 동작을 확인합니다. [원복 시 두 Gateway를 먼저 복구](docs/deployment-decision.md#검증-실패와-조회-전환-원복)합니다. |
| 지역 간 통신 | 서울·대전의 직접 호출은 양방향으로 실패하고 업무에 필요한 중앙·지역 간 호출은 성공합니다. |
| 지역 격리 | 서울 대여·반납 이벤트가 반영될 때마다 양쪽 Station을 조회합니다. 서울 42번 대여소는 5 → 4 → 5대로 변하고 대전 42번 대여소는 최초 수량을 유지합니다. |
| 전국 중복 대여 | 서울에서 대여 중인 이용자의 대전 추가 대여는 거절되며 이용권이 중복 차감되지 않습니다. |
| Kafka 복구 | 브로커 로그를 보존한 시험에서 재시작 후 미처리 이벤트를 소비합니다. Outbox 재발행이나 중복 수신에도 같은 반납 건의 마일리지는 한 번만 적립됩니다. |
| Gateway 장애 | [두 AZ의 배치와 준비 상태](#eks-워크로드-배치)를 확인한 뒤 한쪽 Gateway를 중단합니다. 다른 AZ에서 요청이 처리되고 복구 후 다시 양쪽이 준비되는지 확인합니다. |
| 확장과 회복 | 한 지역에 부하를 가해 다른 지역의 응답 시간·오류율, HPA의 Pod 수, Cluster Autoscaler의 워커 수를 Prometheus와 Grafana로 비교합니다. 부하 해제 후 기본 워커 5대로 복귀하는지 확인합니다. |

부하 시험 전 응답 시간·오류율 목표와 자동 확장 기준을 합의합니다. 기본 용량 복귀를 확인한 뒤 [당일 종료와 다음 시험 준비](#시험일별-종료와-복원)를 진행합니다.

### 장애가 발생하면

| 원인 | 복구 PR에 담을 변경 | 복구 후 확인 |
| --- | --- | --- |
| 특정 지역 이미지 | 해당 overlay와 발행 기록을 직전 정상 SHA·digest로 복원하고 구버전 Flyway 실행 차단 | 해당 지역 롤아웃·API와 다른 지역 버전 |
| 공통 YAML | 원인이 된 `base/` 변경 복원 | 이를 참조하는 모든 지역의 최종 YAML과 서비스 |
| 공유 ALB | [Controller·Ingress 구성](kubernetes/ingress/README.md#승인-후-기동과-복구)의 잘못된 설정만 복원하고 그룹과 Ingress를 유지 | 기존 ALB 식별자와 리스너, 두 대상 그룹의 상태와 실제 응답 |
| Gateway 경로 | `common/gateway/routes.yaml`에서 승인된 한 번호의 상태만 복원하고 철거 번호는 유지 | 중앙·서울·대전 API의 수신 서비스와 웹 응답 |
| AI 모델 | 해당 모델의 S3 경로만 직전 검증 버전으로 복원 | 실제 로드한 버전과 예측 결과 |

복구도 [배포 승인 절차](#서버와-ai-모델-배포)를 따릅니다. 배포 전 `main` 대비 전체 변경을 검토하고 복구 후 [배포 완료 기준](#배포-완료-기준)을 다시 확인합니다.

#### 대전 변경이 대기 중일 때 서울만 복구하는 예시

[PR 규칙](.github/workflows/pr-rules.yml)은 `develop → main` 배포만 허용합니다. 아래는 운영 전에 합의하고 시험할 절차안입니다. 미배포 변경이 섞여 있으면 도구가 자동으로 제외하거나 되돌리지 않고 중단합니다.

1. 전체 diff에 대전의 미배포 변경이 섞여 있으면 병합을 멈추고 대전 변경 커밋과 서울의 직전 정상 이미지 태그를 기록합니다.
2. 담당자와 대전 변경을 먼저 분리해 `develop`과 `main`의 전체 트리가 일치하도록 합니다. 서울 Rental의 복구 패치만 새 작업 PR로 검토하여 `develop`에 반영합니다.
3. `develop → main` PR의 전체 diff와 렌더링 결과에 서울 Rental의 복구만 남았는지 확인하고 승인 후 배포합니다. 서울 정상화와 대전·중앙 버전 유지를 확인합니다.
4. 기록한 대전 변경을 별도 작업 PR로 `develop`에 다시 반영합니다. 대전 배포는 별도로 승인합니다.

## 비용 관리

### AWS 사용 신청 일정

시험일마다 **09:00–18:00 KST**에 기동·시험·복원·종료를 진행하는 계획입니다. 구축·통합 6일 54시간과 부하·복구 2일 18시간을 합쳐 **8일, 총 72시간**입니다.

| 날짜 | 구분 | 계획 | 시간 |
| --- | --- | --- | ---: |
| 2026년 12월 29일, 2027년 1월 6일 | 구축·통합 | 동결 전 조기 사용 계획. 각 일정의 AWS 사용 승인을 확인한 경우에만 진행 | 18시간 |
| 2027년 1월 13–15일 | 구축·통합 | 동결 버전으로 구축·배포, 서비스·AI 통합 검증 | 27시간 |
| 2027년 1월 19–20일 | 부하·복구 | 부하·자동 확장·장애 복구 시험과 기본 용량 복원 | 18시간 |
| 2027년 1월 21일 | 구축·통합 | 최종 검증, 시연 자료 인계, 승인된 자원 정리 | 9시간 |
| **합계** | | | **72시간** |

### 시험일별 종료와 복원

2026년 12월 29일 09:00부터 2027년 1월 21일 18:00까지 **경과 561시간 중 시험 72시간, 시험 사이 공백 489시간**입니다. 아래 운영안은 조기 사용 이틀을 포함합니다. 승인 범위에 따라 일정이 바뀌면 실제 가동 시간과 공백을 다시 계산합니다.

| 시험일 | 시작 확인 | 종료 확인 | 다음 시작까지 |
| --- | --- | --- | ---: |
| 12월 29일 | 조기 사용 승인과 구축 범위 확인 | 보존·과금 승인 확인, 공통 종료와 RDS 자동 재시작 시점 기록 | 183시간 |
| 1월 6일 | 조기 사용 승인 및 장기 공백 후 자원 상태 확인 | 시험 결과 기록, 공통 종료 및 동결 전 보존 범위 확인 | 159시간 |
| 1월 13일 | 동결 버전과 승인 범위 확인, 기본 워커 5대 준비 | 구축 결과 저장, 준비된 자원부터 공통 종료 | 15시간 |
| 1월 14일 | 공통 복원, 서비스 배포와 연결 확인 | 배포 버전 기록, 공통 종료 | 15시간 |
| 1월 15일 | 공통 복원, 서비스·AI 통합 시험 | 이벤트 반영 대조, 장기 보존 항목 승인 및 공통 종료 | 87시간 |
| 1월 19일 | 공통 복원, 기본 응답 확인 후 부하·확장 시험 | 부하 해제와 기본 5대 복귀 확인 후 공통 종료 | 15시간 |
| 1월 20일 | 공통 복원, 확장 후 두 AZ의 준비 상태를 확인한 뒤 장애 시험 | 장애 복구와 기본 5대 복귀 확인 후 공통 종료 | 15시간 |
| 1월 21일 | 공통 복원, 최종 통합 검증과 자료 인계 | 공통 종료, 승인된 자원 정리와 잔여 과금 확인 | — |

**첫 공백은 [RDS 연속 정지 한도 7일](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_StopInstance.html)을 15시간 초과합니다.** 예를 들어 12월 29일 18:00에 정지가 완료되면 1월 5일 18:00경 자동 재시작될 수 있습니다. 조기 구축 전에 추가 가동 비용과 상태 확인 담당자를 정하고, 실제 정지 완료 시각을 기준으로 재시작 예정 시점을 기록합니다. 공백 중 사용 승인이 없으면 해당 기간을 피하도록 DB 구축 일정을 조정합니다.

#### 공통 종료

1. **쓰기를 멈추고 이벤트를 대조합니다.** 새 요청과 예약 작업을 막고 소비자는 유지합니다. 매일 초기화하는 시험은 Account 원본에서 시험 세션을 먼저 종료해 이때 생기는 이벤트까지 포함합니다. Outbox 미발행 건과 연쇄 발행·재시도를 모두 처리한 뒤 발행을 멈춥니다. [Kafka 소비 그룹](https://kafka.apache.org/42/operations/basic-kafka-operations/)별로 대상 토픽의 모든 파티션에서 커밋 오프셋이 로그 끝에 도달했는지(`LAG=0`) 확인합니다. 이벤트 ID별 Station 재고·적립 결과와 미처리 오류도 대조합니다.
2. **삭제 가능 여부를 판정합니다.** 오프셋이 없거나 처리 누락·실패가 남으면 로그 볼륨 삭제를 보류합니다. 이미 발행된 이벤트는 Outbox만으로 복구가 보장되지 않습니다. 보존과 재처리 승인을 요청하고 추가 시간·비용을 기록합니다. 이상이 있으면 후속 종료 단계로 진행하지 않습니다.
3. **업무 서비스와 데이터 계층을 종료합니다.** Argo CD의 자동 동기화와 HPA·Cluster Autoscaler의 자동 조정을 중단합니다. 원래 설정을 기록하고 업무 서비스와 소비자의 희망 복제본을 0으로 내립니다. 예약 작업도 중단 상태를 유지합니다. 연결 종료와 Kafka 정상 정지를 확인하고 [보존·종료 절차](terraform/modules/kafka/README.md#재시작과-폐기)를 따릅니다. `kafka = null`은 EC2와 로그가 있는 루트 디스크를 삭제합니다. [RDS를 정지](terraform/modules/rds/README.md#일일-정지와-복원)할 때는 Terraform 입력을 유지합니다. 매일 초기화하는 시험은 승인 후 [Redis를 Terraform으로 삭제](terraform/modules/redis/README.md#시험-종료와-재개)합니다. 세션·호출 제한을 이어서 시험할 때는 사전에 보존 범위와 비용을 승인받습니다.
4. **워커를 0대로 내립니다.** Pod 중단 예산과 진행 중인 작업을 확인하고 승인된 운영자가 클러스터 밖에서 안전하게 비운 그룹부터 EKS 관리형 노드 그룹의 `minSize`와 `desiredSize`를 0으로 설정합니다. 플랫폼 그룹은 마지막에 내립니다. 다음 시험에 유지할 내부 ALB의 마지막 Ingress를 삭제하거나 Controller 권한을 회수하지 않습니다. 5개 그룹의 실제 워커와 대체 인스턴스가 모두 0대인지 확인합니다. [일일 정지](terraform/modules/eks/README.md#일일-정지와-복원) 동안 Terraform 변경을 보류하고 기존 그룹별 용량 입력을 유지합니다.

[Auto Scaling 그룹의 인스턴스만 중지하면 교체될 수 있습니다.](https://docs.aws.amazon.com/autoscaling/ec2/userguide/health-checks-overview.html) [노드 그룹 용량 축소](https://docs.aws.amazon.com/eks/latest/userguide/update-managed-node-group.html)는 Pod 중단 예산을 자동으로 지키지 않으므로 안전하게 비울 수 없으면 축소를 보류합니다.

#### 공통 복원

1. 승인된 운영자가 AZ별 NAT와 S3 경로를 확인한 뒤 **클러스터 밖에서** EKS [노드 그룹 용량](https://docs.aws.amazon.com/eks/latest/APIReference/API_NodegroupScalingConfig.html)을 조정합니다. 플랫폼 그룹부터 최소·희망 1대, 최대 2대로 복원합니다. 첫 워커가 `Ready`가 되면 나머지 네 그룹도 같은 기준으로 복원합니다. Controller 사용 시 웹훅 TLS와 기존 ALB·Ingress 연결을 확인한 뒤 [대상 Pod 등록](kubernetes/ingress/README.md)을 준비합니다.
2. RDS를 기동하고 Kafka 전용 EC2와 브로커를 복원하거나 재생성합니다. 보존한 로그는 오프셋과 미처리 건부터 대조합니다. 새 볼륨이면 토픽·권한·소비 시작점을 다시 설정하고 사설 DNS와 인증서를 대조합니다. Redis를 재생성하면 연결 주소를 갱신합니다.
3. 데이터 계층이 준비되면 소비자와 업무 API의 복제본을 복원합니다. 소비 그룹 연결과 처리 상태를 확인하고, 초기화한 환경에서 기존 세션 거부와 재로그인, 요청 횟수의 초기값·증가·한도 초과 시 차단을 검증합니다. 세션 누락 시 Account 원본을 확인하고 검증에 실패하면 접근을 거절합니다. 로그인·인증번호 한도 증가 실패 시 요청 차단과 Tenant 상태 복구를 [장애별 연동 시험](terraform/modules/redis/README.md#장애별-연동-시험)으로 확인합니다.
4. 승인된 설정과 대조한 뒤 Argo CD 동기화와 자동 확장을 재개합니다. 기본 워커 5대와 배포 버전, 인증·지역별 응답을 확인합니다. ALB를 사용한다면 두 대상 그룹의 등록·정상 상태도 확인한 뒤 예약 작업과 시험 트래픽을 재개합니다. 미해결 이벤트나 복원 실패가 있으면 시험을 보류합니다.

### EC2와 EBS

서울 리전 v0.45 공개 견적의 세전 금액입니다. 그룹별 워커 상한과 Kafka 전용 EC2 1대를 포함하며, Terraform의 워커와 Kafka 루트 볼륨은 각각 gp3 30GiB입니다.

| 구분 | 중앙·서울·대전·플랫폼(t3.large) | AI(t3.medium) | Kafka(t3.medium) | 전체 | EC2·EBS(USD) |
| --- | ---: | ---: | ---: | ---: | ---: |
| 구축·통합 54시간 | 4 | 1 | 1 | 6대 | 29.28 |
| 부하·복구 18시간 | 8 | 2 | 1 | 최대 11대 | 18.53 |
| **합계** | | | | | **47.81** |

### 공통 인프라

공통 항목은 두 시험을 합쳐 한 번만 더합니다. 견적에는 EC2·RDS·Redis의 시험 시간 **72시간**과 EKS 제어 영역·내부 ALB·NAT Gateway 2개·공인 IPv4 2개의 유지 시간 **월 730시간**을 각각 반영했습니다.

| 공통 항목 | 공개 견적에 사용한 기준 | 금액(USD) |
| --- | --- | ---: |
| EKS | 클러스터 1개 · 월 730시간 | 73.00 |
| VPC | [AZ별 NAT·공인 IPv4, 데이터 처리·전송 및 S3 경로](#vpc-세부-견적) | 95.62 |
| 내부 ALB | 1개 · 월 730시간 | 17.01 |
| RDS PostgreSQL | db.t4g.medium · Single-AZ · 인스턴스 72시간, 스토리지 gp2 50GB | 13.89 |
| AWS WAF | Web ACL 1개·사용자 지정 규칙 2개 한 달, 요청 120만 건 | 7.72 |
| CloudFront | 전송 50GB, HTTPS 요청 120만 건 | 7.50 |
| S3 Standard | 검증된 AI 모델 100GB | 2.50 |
| ElastiCache Redis | cache.t4g.micro · 노드 1대, 복제본 없음 · 72시간 | 1.73 |
| ECR | 컨테이너 이미지 10GB | 1.00 |
| **공통 합계** | | **219.97** |

**세전 합계는 47.81 + 219.97 = 267.78 USD**입니다. 견적 환율 1,339.10원/USD를 적용하면 약 **358,584원**입니다. 실제 청구액은 자원별 가동·보존 기간 및 사용량에 따라 달라집니다. 이전 v0.34 신청 이력은 51시간·세전 206.04 USD입니다.

#### VPC 세부 견적

| 항목 | 금액(USD) |
| --- | ---: |
| NAT Gateway 2개 × 730시간 | 86.14 |
| NAT 데이터 처리 | 1.78 |
| 공인 IPv4 2개 × 730시간 | 7.30 |
| 리전 내 데이터 전송 | 0.40 |
| S3 Gateway Endpoint 1개 자체 요금 | 0.00 |
| **VPC 합계** | **95.62** |

### 실제 비용이 달라지는 조건

- **워커와 Kafka** — 공백 내내 기본 워커 5대와 Kafka 1대를 켜 두면 각각 2,445·489 인스턴스시간이 추가됩니다. Kafka를 중지해도 로그를 담은 gp3 30GiB에는 [EBS 보관 비용](https://aws.amazon.com/ebs/pricing/)이 발생합니다. [볼륨 삭제 설정](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/preserving-volumes-on-termination.html)과 로그 보존 기간, 미처리 이벤트의 복구 가능성을 확인합니다.
- **Redis** — [노드](https://aws.amazon.com/elasticache/pricing/)를 계속 가동하면 489시간이 추가되고 키의 TTL은 계속 경과합니다. 삭제 후 재생성하면 세션과 요청 한도 상태가 초기화되므로 접근 권한을 다시 검토하고 주소·인증·한도 동작을 검증합니다.
- **RDS** — 계속 가동하면 489시간이 추가됩니다. [정지 중](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_StopInstance.html)에도 스토리지·백업 비용이 남습니다. 자동 재시작, 스냅샷, Secrets Manager 및 복원 지연에 따른 비용도 확인합니다. 공개 견적은 gp2, [Terraform 구현](terraform/modules/rds/main.tf)은 gp3이므로 승인 전에 gp3 기준 금액을 다시 확인합니다.
- **월 기준 자원** — 워커를 0대로 줄여도 EKS 제어 영역과 유지 중인 내부 ALB, [NAT와 공인 IPv4](https://aws.amazon.com/vpc/pricing/)는 과금됩니다. 월 730시간에 공백 489시간을 중복 합산하지 않습니다. Terraform은 72시간 후 자동 종료하거나 NAT를 자동 삭제하지 않습니다.

마지막 시험 후에는 로드 밸런서, NAT Gateway, 워커, 캐시, 볼륨, 공인 IP 등 남은 자원과 요금을 확인합니다. AWS 인증 정보, 비밀 값, Terraform 상태와 저장한 실행 계획은 Git에 올리지 않습니다.

## 관련 문서

- **현행** — [인프라 폴더 구조 v3와 파일별 역할](docs/infra-v3.md) · [서비스 배포 목록](docs/service-inventory.md) · [배포 방식 결정 기록](docs/deployment-decision.md) · [팀 협업 규칙](https://github.com/MoDuTa/.github/blob/main/CONTRIBUTING.md)
- **이전 자료** — [폴더 구성안 v2](docs/infra-v2.md) · [v2 구조도 PDF](docs/MoDuTa-Infra-Structure-v2.pdf) · [도시별 배포 전략 초안](docs/deployment.md). 이전 자료의 요청 경로, Helm 배포 예시, 노드 수와 동결 전 계정 사용 계획은 현행 기준으로 사용하지 않습니다.
