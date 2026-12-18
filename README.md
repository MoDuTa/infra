# 모두타 인프라

모두타는 여러 지자체의 공공자전거를 한곳에서 운영하는 플랫폼입니다. 이 저장소는 시민 앱, 재배치 기사 앱, 관리자 웹을 지원하는 **AWS 인프라와 지자체별 서비스 배포 설정**을 관리합니다.

서울과 대전은 AWS 서울 리전의 EKS 클러스터 하나를 공유하도록 설계했습니다. 중앙 서비스는 전국 중복 대여 확인, 이용권·미납 청구와 결제를 맡고, 지자체별 서비스는 자전거 대여·반납과 대여소 관리를 맡습니다. 서울의 대여 서비스만 업데이트하면 대전과 중앙은 기존 버전을 유지합니다.

> **클라우드 아키텍처 v0.34 · 2026년 12월 18일**<br>
> 현재 GitHub Actions에서 PR 규칙과 관리자 웹 Helm 차트를 검사합니다. Terraform·Kustomize·Argo CD 연동은 구현 예정입니다. 부트캠프 AWS에는 **2027년 1월 12일로 예정된 코드 동결이 끝난 뒤** 배포합니다.

[처음 시작하기](#처음-시작하기) · [폴더 구조](#폴더-구조) · [요청 경로](#요청이-서비스에-도달하는-과정) · [서울만 변경하기](#서울만-변경하기) · [배포 확인과 복구](#배포-확인과-복구) · [비용 관리](#비용-관리)

## 구축할 인프라

Terraform으로 AWS 자원을 만들고, Kubernetes 설정으로 각 서비스가 사용할 이미지와 실행 위치를 지정합니다. 앱 소스와 이미지 빌드는 각 서비스 저장소에서 관리합니다.

| Terraform 모듈 | 구성할 자원 | 모두타에서 맡는 역할 |
| --- | --- | --- |
| `network/` | VPC, 서브넷, 라우팅, 보안 그룹 | 두 가용 영역에 워커와 데이터 저장소를 배치할 네트워크 구성 |
| `iam/` | IAM 역할과 정책 | 배포 작업과 실행 중인 서비스에 필요한 권한 구분 |
| `eks/` | EKS 클러스터와 노드 그룹 | 중앙·서울·대전·AI·플랫폼 워크로드 배치 |
| `gateway/` | CloudFront, AWS WAF, VPC 오리진 | 요청 빈도와 `/ops` 접근을 제한하고 허용한 요청을 내부 ALB에 전달 |
| `rds/` | RDS for PostgreSQL | 회원, 대여·반납 이력, 처리 대기 이벤트 저장 |
| `redis/` | ElastiCache for Redis | 지자체·대여소별 자전거 현황 캐시 |
| `kafka/` | Kafka 전용 EC2와 gp3 볼륨 | 반납 이벤트를 전달하고 EC2 중지 중에도 로그를 보관 |
| `ecr/` | ECR | 서비스별 컨테이너 이미지를 커밋 단위로 보관 |
| `s3/` | S3 | 검증을 통과한 예측·추천 모델을 버전별로 보관 |

모듈 경로는 `terraform/modules/` 기준입니다. 이 문서에서는 **AWS 실행 환경**을 `sandbox`와 `demo`로, **서비스를 제공할 지자체**를 `seoul`과 `daejeon`으로 구분합니다.

## 처음 시작하기

| 단계 | 작업 장소 | 진행할 일 | 다음 단계로 넘어가는 기준 |
| --- | --- | --- | --- |
| 기능 개발 중 | 로컬·GitHub Actions | Terraform 모듈과 배포 YAML 작성 | 코드 형식과 구성을 검사하고 지역별 최종 YAML 비교 |
| 동결 전 사전 검증 | 팀원 개인 AWS 계정 · `sandbox` | 사용 가능 서비스와 크레딧 확인 후 VPC·서브넷 등 최소 자원만 시험 | 생성 후 다시 실행한 `plan`에서 변경 0건 확인 |
| 사전 검증 직후 | `sandbox` | 시험 자원 삭제, 잔여 자원·비용 확인 | 검증한 커밋과 결과를 기록하고 동결까지 대기 |
| 2027년 1월 12일 예정 | GitHub | 기능 구현 완료 확인, 변경분 재검증 | 배포할 서비스·인프라 커밋과 모델 버전 확정 |
| 코드 동결 후 | 부트캠프 AWS · `demo` | 권한·할당량 확인, 새 실행 계획 검토, EKS와 데이터 계층 구축 | 서비스 배포 후 기능·지역 격리·부하·복구 시험 통과 |

두 계정은 인증 정보와 Terraform 상태를 분리합니다. `sandbox`에서 만든 실행 계획은 `demo`에서 재사용하지 않습니다. EKS와 실제 서비스 연동은 동결 후에 검증합니다.

### 지금 실행할 수 있는 검사

저장소 루트에서 Helm으로 기존 관리자 웹 차트를 검증할 수 있습니다. 이 명령은 클러스터에 배포하지 않습니다.

```sh
helm lint --strict charts/admin-web
helm template admin-web charts/admin-web
```

[관리자 웹 차트 검사](https://github.com/MoDuTa/infra/blob/develop/.github/workflows/admin-web-helm.yml)는 차트나 검사 파일을 변경한 PR에서 실행됩니다. 이미지 태그 변경과 Service의 대상 포트를 확인합니다. **v2 서비스 배포에는 Kustomize를 사용합니다.**

### Terraform과 Kustomize 구현 후 실행할 검사

아래는 해당 디렉터리를 구현한 뒤 깨끗한 작업 사본에서 실행할 예시입니다. 초기화할 때 공급자와 모듈을 내려받을 수 있어야 합니다.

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

정적 검사를 마친 뒤 실제 계정에서 작업할 때는 대상 계정과 상태 저장 위치를 확인하고 해당 환경의 백엔드를 초기화합니다. 자원 생성 전에는 생성·변경·삭제 목록을 검토합니다.

## 폴더 구조

[폴더별 역할과 YAML 예시](docs/infra-v2.md) · [v2 폴더 구조도 PDF](docs/MoDuTa-Infra-Structure-v2.pdf)

아래 표는 v0.34에 맞춰 정리한 폴더 구성안 v2의 예시 경로입니다. 기존 `charts/admin-web/`은 관리자 웹 차트 검증용으로 유지합니다.

| 경로 | 관리할 내용 |
| --- | --- |
| `terraform/bootstrap/` | 공유 상태 저장소가 없을 때 최초 한 번 준비 |
| `terraform/environments/sandbox/` | 사전 검증에 쓸 모듈과 계정별 상태 설정 |
| `terraform/environments/demo/` | 실제 배포에 쓸 전체 모듈과 상태 설정 |
| `terraform/modules/` | 두 환경에서 재사용할 AWS 자원별 코드 |
| `kubernetes/common/` | 관리자 웹, Spring Cloud Gateway, 중앙 Rental, Billing, Payment 등 공통 서비스 |
| `kubernetes/common/gateway/routes.yaml` | 공통 API와 지자체 코드별 API를 담당 Service에 연결하는 게이트웨이 설정 |
| `kubernetes/base/{rental,station}/` | 지자체마다 배포할 서비스의 기본 Deployment와 Service |
| `kubernetes/overlays/{seoul,daejeon}/` | 각 지역이 사용할 서비스, 네임스페이스, 이미지 태그, 노드 조건 |
| `kubernetes/ingress/` | 내부 ALB 하나에서 API는 Spring Cloud Gateway로, 웹 페이지는 Next.js로 연결 |
| `kubernetes/ai/` | 서울·대전 수요 예측과 공용 마일리지 추천 서비스의 모델 경로 |
| `kubernetes/monitoring/` | Prometheus 수집 설정과 Grafana 대시보드 |
| `argocd/apps/` | Argo CD가 읽을 Git 경로와 배포 대상 네임스페이스 |
| `.github/workflows/` | 기존 PR 검사와 추가 예정인 Terraform·중앙 및 지역별 YAML 검사 |
| `scripts/` | 초기 설치와 배포 후 응답 확인 자동화 |
| `docs/` | 설계 기준, 검증 결과, 배포·복구 절차 |

각 Terraform 환경에서 `main.tf`는 모듈을 연결하고, `variables.tf`는 입력값을, `outputs.tf`는 다른 구성에서 사용할 출력값을 정의합니다. `backend.tf`에는 해당 환경의 상태 저장 위치를 지정합니다.

## 요청이 서비스에 도달하는 과정

```mermaid
flowchart TD
    U["시민 앱 · 기사 앱 · 관리자 웹"] --> CF["CloudFront"]
    WAF["AWS WAF"] -.->|"웹 ACL 연결"| CF
    CF --> ORIGIN["VPC 오리진"]
    ORIGIN --> ALB["내부 ALB"]
    RULE["공통 Ingress"] -.-> CTRL["AWS Load Balancer Controller"]
    CTRL -.->|"경로 규칙 반영"| ALB
    ALB -->|"웹 페이지"| NEXT["관리자 웹 · Next.js"]
    ALB -->|"/api"| GW["Spring Cloud Gateway"]
    NEXT -->|"서버 렌더링용 API 조회"| GW
    GW -->|"공통 API"| COMMON["중앙 서비스"]
    GW -->|"서울 코드"| SEOUL["서울 서비스"]
    GW -->|"대전 코드"| DAEJEON["대전 서비스"]
```

실선은 요청 경로, 점선은 설정이 적용되는 관계를 나타냅니다. 서울의 지자체 코드를 `001`로 가정하면 대여 요청은 다음 순서로 처리됩니다.

1. 시민 앱이 `/api/t/001/rentals`를 호출합니다. CloudFront에 연결한 AWS WAF는 요청 빈도를 제한하고, `/ops`와 그 하위 경로는 허용된 네트워크에서만 접근하도록 합니다.
2. CloudFront가 VPC 오리진을 통해 요청을 내부 ALB로 보냅니다. ALB는 API 요청을 중앙 워커의 Spring Cloud Gateway로, 웹 페이지 요청을 Next.js로 전달합니다. Next.js도 서버 렌더링에 필요한 데이터를 게이트웨이에서 조회합니다.
3. Spring Cloud Gateway가 인증·인가, 세션과 호출 한도를 확인합니다. 지자체 코드와 업무 경로를 보고 `001`의 대여 요청을 서울 Rental Service로 보냅니다. 공통 API는 지자체 코드 없이 중앙 서비스로 연결합니다.
4. 서울 Rental은 중앙 Rental을 통해 전국 중복 대여 여부를 확인합니다. 이미 대여 중이면 요청을 거절하고, 조건을 충족하면 Billing에 이용권 사용을 요청합니다. 결제 승인·취소·환불은 Payment가 담당합니다.

### 내부 ALB 하나를 공유하는 기준

- **웹과 API 구분** — AWS Load Balancer Controller가 공통 Ingress 규칙을 내부 ALB에 반영합니다. `kubernetes/ingress/api.yaml`의 `/api` 경로를 `Prefix`로 지정해 Spring Cloud Gateway에 연결하고, `kubernetes/ingress/web.yaml`의 기본 경로 `/`는 Next.js에 연결합니다.
- **같은 ALB 사용** — 두 Ingress에 같은 [IngressGroup](https://kubernetes-sigs.github.io/aws-load-balancer-controller/latest/guide/ingress/annotations/#ingressgroup) 이름(`alb.ingress.kubernetes.io/group.name: moduta-demo`)과 `alb.ingress.kubernetes.io/scheme: internal`을 지정합니다. 같은 리스너에서 `alb.ingress.kubernetes.io/group.order`를 API `10`, 웹 `900`으로 지정해 API를 먼저 평가합니다. Ingress 변경 권한은 신뢰할 수 있는 배포 주체로 제한합니다.
- **지역 구분** — 지역별 경로는 `kubernetes/common/gateway/routes.yaml`에서 관리합니다. 배포 후 두 Ingress의 ALB DNS 이름이 같은지 확인하고, 서울·대전 요청이 게이트웨이를 거쳐 각 지역의 Service에 도착하는지 로그로 확인합니다.

## EKS 워크로드 배치

| 노드 그룹 | 주요 워크로드 | 배치 기준 |
| --- | --- | --- |
| 중앙 | Spring Cloud Gateway, 중앙 Rental(전국 중복 대여 확인), Billing(이용권·미납 청구), Payment(결제 승인·취소·환불), 계정, 테넌트, 정책, 정산, 마일리지 | `kubernetes/common/`에서 한 번 배포 |
| 서울 | 서울 Rental(대여·반납), 대여소, 자전거, 현장 운영, 신고, 외부 연동 | `kubernetes/overlays/seoul/`에서 서울 네임스페이스와 워커 지정 |
| 대전 | 대전 Rental(대여·반납), 대여소, 자전거, 현장 운영, 신고, 외부 연동 | `kubernetes/overlays/daejeon/`에서 대전 네임스페이스와 워커 지정 |
| AI | 서울 수요 예측, 대전 수요 예측, 마일리지 추천 | 모델별로 버전과 배포 대상 구분 |
| 플랫폼 | AWS Load Balancer Controller, Argo CD, Prometheus, Grafana, Cluster Autoscaler | 배포, 관측, 워커 확장 관리 |

네임스페이스는 리소스를 구분하고 노드 선택 조건은 Pod의 실행 위치를 정합니다. 복제본이 두 개이고 각 가용 영역에 여유 워커가 있을 때는 서로 다른 영역에 배치되는지 확인합니다. Kafka 전용 EC2는 EKS 워커 수에서 제외합니다.

## 지자체별 배포

Spring Cloud Gateway, 중앙 Rental, Billing, Payment는 `kubernetes/common/kustomization.yaml`에서 관리합니다. 서울과 대전의 지역 Rental은 각 지역의 `kustomization.yaml`에서 같은 `kubernetes/base/rental/`을 참조하고, 지역별로 달라지는 값만 지정합니다.

### 서울만 변경하기

예를 들어 대여 서비스의 새 이미지가 ECR에 올라오면 `kubernetes/overlays/seoul/kustomization.yaml`에서 해당 이미지의 `newTag`만 변경합니다.

```yaml
# 서울 대여 서비스 설정 예시
apiVersion: kustomize.config.k8s.io/v1beta1
kind: Kustomization
namespace: seoul
resources:
  - ../../base/rental
images:
  - name: rental
    newTag: "a1b2c3d"
patches:
  - path: patch-node.yaml
```

`rental`과 `a1b2c3d`는 예시입니다. 실제로는 기본 Deployment에 쓴 이미지 이름과 ECR에 발행한 커밋 태그를 사용합니다. `argocd/apps/seoul.yaml`의 배포 경로는 `kubernetes/overlays/seoul`입니다.

| 변경하려는 내용 | 수정 위치 | PR에서 확인할 결과 |
| --- | --- | --- |
| 서울 대여 서비스 버전 | `overlays/seoul/kustomization.yaml` | 서울 Rental 이미지만 변경되고 대전·중앙 Rental의 이미지 태그와 최종 YAML은 동일 |
| 모든 지역의 기본 상태 검사 주기 | `base/rental/deployment.yaml` | 기본값을 쓰는 지역에만 반영되고 개별 지정값은 유지 |
| 대전의 요청 경로 | `common/gateway/routes.yaml` | 대전 경로가 대전 Service에 연결되고 서울·공통 경로는 유지 |
| 새 지자체 참여 | 새 지역의 overlay, 게이트웨이 경로와 Argo CD Application | 기존 지역 설정은 유지되고 새 지역의 경로·격리·노드 용량 충족 |

위 표의 상대 경로는 `kubernetes/` 기준입니다. 지역별로 값을 지정하면 해당 값이 기본값보다 우선합니다. PR마다 중앙과 각 지역의 최종 YAML을 생성하고 변경 전후를 비교하도록 `.github/workflows/manifests-check.yml`을 추가할 예정입니다.

**서울만 배포한 뒤** 대전·중앙 Rental의 실행 이미지가 배포 전과 같은지 확인합니다. 서울에서 자전거를 대여 중인 사용자가 대전에서 추가 대여를 요청하면 거절되고, 기존 서울 대여는 유지돼야 합니다.

신규 지역은 테넌트 등록과 데이터·정책 연동도 확인합니다. 전용 워커가 필요하면 Terraform의 노드 그룹 설정도 함께 검토합니다.

## 배포 연동 후 빌드와 승인 절차

1. **이미지 발행** — 서비스 저장소에서 `main` 병합 후 GitHub Actions가 테스트와 빌드를 수행하고 커밋 SHA를 태그로 붙여 ECR에 발행합니다.
2. **배포 설정 검토** — `infra/develop`에서 작업 브랜치를 만들고 대상 서비스의 태그를 변경합니다. PR에 대상 지역, 이전·신규 태그, 다른 지역의 변경 여부를 적습니다.
3. **변경 통합** — 작성자 외 리뷰어 1명 이상이 승인하고 필수 검사와 리뷰 대화 해결을 마치면 작업 PR을 `develop`에 Squash merge합니다.
4. **배포 승인** — 별도 `develop → main` PR에서 전체 차이를 검토합니다. 함께 배포하면 안 되는 변경이 없는지 확인한 뒤 Merge commit으로 병합합니다.
5. **클러스터 반영** — Argo CD가 `infra/main`의 승인된 설정을 EKS에 동기화합니다. 워커가 해당 이미지를 ECR에서 내려받아 새 Pod를 실행합니다.

Terraform으로 관리하는 AWS 자원 변경은 해당 환경에서 실행 계획과 적용 결과를 따로 확인합니다. 위 GitOps 절차는 Kubernetes 서비스 배포에 적용합니다.

## 데이터와 AI 모델

**반납 이벤트 처리 예시**<br>
반납 이력과 발행 대기 이벤트를 PostgreSQL의 한 트랜잭션에 저장합니다. Kafka로 이벤트를 전달한 뒤 적립 조건을 확인합니다. Kafka 장애 중에는 반납이 완료돼도 마일리지는 적립 대기 상태가 될 수 있습니다. 복구 후 같은 이벤트를 다시 받아도 한 번만 적립되는지 검증합니다.

**대여소 현황**<br>
Redis에서는 지자체 코드와 대여소 ID를 함께 사용합니다. 서울과 대전에 같은 번호의 대여소가 있어도 한쪽의 대여·반납이 다른 쪽의 재고에 영향을 주지 않아야 합니다.

**수요 예측과 마일리지 추천**<br>
AI팀은 현재 로컬에서 모델을 학습·검증하고 MLflow로 실험을 기록합니다. 배포 연동 후에는 GitHub Actions가 검증을 통과한 모델을 S3의 버전별 경로에 올리고, EKS의 예측·추천 서비스가 지정된 버전을 읽습니다.

예를 들어 서울 모델만 교체할 때는 `kubernetes/ai/`에서 서울 모델 경로만 `models/seoul/v3/`로 변경합니다. 앱 이미지, 대전 수요 예측 모델, 공용 마일리지 추천 모델은 그대로 둡니다. 학습 데이터와 실험 기록은 배포 대상에서 제외합니다.

## 배포 확인과 복구

### 배포 완료 기준

- [ ] Argo CD에서 확인한 배포 커밋이 승인된 `infra/main` 커밋과 일치하고, 동기화 상태는 `Synced`, 리소스 상태는 `Healthy`입니다.
- [ ] 대상 Deployment의 롤아웃이 끝났고 새 버전의 Pod가 목표 수만큼 `Ready`입니다.
- [ ] 새 Pod가 지정한 이미지를 사용하고 대상 노드 그룹에 배치됐습니다. 두 가용 영역을 사용하는 시험에서는 새 복제본의 분산 배치도 확인했습니다. AI 서비스는 실제로 불러온 모델 버전도 확인했습니다.
- [ ] 관리자 웹과 대상 지역 API의 응답이 정상이고, 변경하지 않은 지역의 서비스 버전은 동일합니다.

기존 Pod가 응답하는 동안에도 API 검사는 성공할 수 있습니다. 새 버전의 준비 상태를 먼저 확인한 후 `scripts/smoke-test.sh`로 실제 요청을 검사합니다.

### 통합 테스트

| 시나리오 | 통과 기준 |
| --- | --- |
| 진입 경로와 접근 제한 | 웹 요청은 Next.js에 도착하고 두 지역의 API 요청은 게이트웨이를 거쳐 각 지역으로 전달됨. 허용망 밖의 `/ops` 접근과 한도 초과 요청은 WAF에서 차단 |
| 게이트웨이 이중화 | 부하 시험 때 중앙 워커 두 대에 게이트웨이 Pod를 가용 영역별로 하나씩 배치하고, 한 Pod를 중단해도 다른 Pod로 API 요청이 전달됨 |
| 서울 대여와 반납 | 같은 대여소의 자전거 재고가 5대 → 4대 → 5대로 변경 |
| 지역 간 중복 대여 | 서울 대여 중 동일 사용자의 대전 대여는 거절되고 대전 재고와 이용권 사용 횟수는 그대로 유지 |
| 지자체 격리 | 서울의 재고 변경이 대전에 반영되지 않고, 서울 전용 관리자 권한으로 대전 관리 API 접근 불가 |
| 이벤트 재처리 | Kafka 재시작 후 보관한 볼륨의 미처리 이벤트를 소비하고 동일 반납 건의 마일리지는 한 번만 적립 |
| 부하와 회복 | Prometheus와 Grafana에서 응답 시간·오류율·Pod 수·워커 수가 부하 해제 후 기준 수준으로 복귀 |

부하 시험에서는 HPA의 Pod 복제본 수와 Cluster Autoscaler의 워커 수를 구분해 관찰합니다. 응답 시간과 오류율의 수치 기준은 시험 전에 확정합니다.

### 장애가 발생하면

| 원인 | 되돌릴 변경 | 복구 후 확인 |
| --- | --- | --- |
| 특정 지역의 새 이미지 | 해당 지역의 이미지 태그를 직전 정상 SHA로 복원 | 해당 지역의 롤아웃과 API 응답 |
| 공통 YAML 변경 | 문제가 된 `base/` 변경을 복원 | 모든 지역의 최종 YAML과 영향받은 서비스 |
| 게이트웨이 경로 변경 | `common/gateway/routes.yaml`의 해당 경로를 직전 정상 설정으로 복원 | 중앙·서울·대전 API의 수신 서비스와 웹 응답 |
| AI 모델 교체 | 해당 모델의 S3 경로를 직전 검증 버전으로 복원 | 로드한 모델 버전과 예측 결과 |

모든 복구 PR에서 `main`과의 전체 차이를 확인합니다. 복구 범위 밖의 변경이 섞여 있으면 병합을 보류합니다. 복구 후에는 [배포 완료 기준](#배포-완료-기준)을 다시 검사합니다.

#### 대전 변경이 대기 중일 때 서울만 복구하는 예시

[현재 PR 규칙](.github/workflows/pr-rules.yml)은 `develop → main` 배포만 허용합니다. 아래는 [장애 서비스 단독 롤백](docs/deployment.md#배포-전-팀이-결정할-항목)을 위해 **운영 전 팀 합의와 검증이 필요한 절차안**입니다.

1. **배포 보류** — `main`과 `develop`의 전체 차이에 대전의 미배포 변경이 섞여 있으면 병합을 멈춥니다. 대전의 변경 커밋과 서울의 직전 정상 이미지 태그를 기록합니다.
2. **복구 범위 분리** — `develop`에서 작업 브랜치를 만들어 대전 변경을 임시로 되돌리고 서울 Rental의 태그를 직전 정상 버전으로 복원합니다. 작업 PR을 검토한 뒤 `develop`에 반영합니다.
3. **서울만 배포** — `develop → main` PR의 전체 차이와 최종 YAML을 다시 비교합니다. 서울 Rental 이미지 변경만 남았을 때 승인·검사를 거쳐 배포합니다. 서울이 정상화되고 대전·중앙 Rental의 버전은 그대로인지 확인합니다.
4. **대전 변경 복원** — 서울 복구가 확인되면 기록한 대전 변경만 새 작업 PR로 `develop`에 다시 반영합니다. 서울의 정상 태그가 유지되는지 확인하고, 대전 배포는 별도 승인 후 진행합니다.

## 비용 관리

2027년 1월 12일 코드 동결 후 부트캠프 AWS(`demo`)에서 EC2를 **6일간 총 53시간** 가동합니다. Kafka의 이벤트 로그를 시험 기간 내내 보관하는 운영안은 **세전 207.91 USD**로, v0.34 신청 견적보다 0.55 USD 높습니다.

| 일정 (한국 시간) | 작업 | EC2 구성 | 가동 시간 |
| --- | --- | --- | ---: |
| 1월 13~15일 매일 09:00–18:00 | 13~14일 인프라 구축·배포, 15일 통합 시험 | EKS 워커 5대 + Kafka 1대 | 27시간 |
| 1월 19~20일 매일 09:00–17:00 | 부하·장애 복구 시험 | EKS 워커 최대 10대 + Kafka 1대 | 16시간 |
| 1월 19~20일 매일 17:00–18:00 | 기본 용량 복원 및 서비스 점검 | EKS 워커 5대 + Kafka 1대 | 2시간 |
| 1월 21일 09:00–17:00 | 최종 검증, 시연 자료 인계 및 자원 정리 | EKS 워커 5대 + Kafka 1대 | 8시간 |

평시에는 5개 노드 그룹에 워커를 한 대씩 둡니다. 부하 시험 중에는 그룹별로 최대 두 대까지 늘려 가용 영역 간 분산을 검증합니다. 야간과 1월 16~18일은 EC2 가동 시간에서 제외하며, 리허설과 발표에는 녹화 자료를 사용합니다.

### Kafka 볼륨 보관에 따른 비용 차이

| 산정 기준 | Kafka EC2 | Kafka gp3 30GB | EC2·EBS 소계 | 공통 인프라 | 세전 합계 |
| --- | ---: | ---: | ---: | ---: | ---: |
| v0.34 신청 견적 · 작업 후 볼륨 삭제 | 53시간 | 53시간 · 0.19 USD | 36.51 USD | 170.85 USD | 207.36 USD |
| 운영안 · Kafka 볼륨 유지 | 53시간 | 200시간 · 0.74 USD | 37.06 USD | 170.85 USD | **207.91 USD** |

- **신청 견적** — 2026년 12월 18일 산출서 기준으로 일반 운영 37시간(20.06 USD)과 부하 테스트 16시간(16.45 USD)을 합산했습니다. 부하 비용에는 추가 워커 5대가 포함됩니다.
- **운영안** — EKS 워커는 매일 작업이 끝나면 인스턴스를 종료하고 연결한 볼륨도 삭제하는 조건입니다. Kafka 전용 EC2는 작업 후 중지하고 같은 gp3 볼륨을 1월 13일 09시부터 21일 17시까지 유지합니다. 최종 복구 시험과 자료 인계 후 볼륨을 삭제합니다.
- **계산 방법** — [gp3 저장 비용](https://aws.amazon.com/ebs/pricing/)은 EC2가 멈춘 시간에도 발생합니다. 서울 리전 견적 단가(GB당 월 0.0912 USD)를 적용합니다. 산출서와 같이 월 730시간 기준으로 환산한 값을 소수 셋째 자리에서 반올림합니다. `30 × 0.0912 × round(200/730, 2) ≈ 0.74 USD`입니다. 신청 견적에 포함된 0.19 USD(일반 0.14 + 부하 0.05)를 이 금액으로 교체합니다.
- **공통 인프라** — EKS, 내부 ALB, NAT, WAF 등의 월 기준 비용과 RDS, Redis, CloudFront, S3, ECR 비용을 한 번만 합산합니다. RDS 인스턴스와 Redis 노드는 53시간, RDS 저장소는 월 기준으로 계산했습니다. Spring Cloud Gateway와 Next.js는 기존 워커를 사용합니다. 동결 전 개인 계정(`sandbox`)의 비용은 제외합니다.

## 협업과 운영 원칙

- AWS 인증 정보, 실제 비밀 값, Terraform 상태 파일과 저장한 실행 계획은 Git에 올리지 않습니다.
- 사전 검증을 마치면 시험 자원을 정리하고 남은 로드 밸런서, 볼륨, 공인 IP와 비용을 확인합니다.
- 공통 YAML 변경 PR에는 중앙과 전체 지자체의 변경 결과를 첨부합니다. 지역별 변경 PR에는 다른 지역에 영향이 없음을 기록합니다.
- 기존 [도시별 배포 전략 초안](https://github.com/MoDuTa/infra/blob/7f48fcc34d909b5fa04533a989600ae5b268f220/docs/deployment.md)의 Helm 예시와 요청 경로는 이전 설계입니다. 요청 경로는 이 문서의 v0.34 기준을 따릅니다. 새 서비스의 배포 설정은 v2의 Kustomize 구조를 따릅니다.

[팀 협업 규칙](https://github.com/MoDuTa/.github/blob/main/CONTRIBUTING.md) · [관리자 웹 CI](https://github.com/MoDuTa/admin-web/blob/develop/.github/workflows/ci.yml) · [AI 모델 관리](https://github.com/MoDuTa/ai-backend/blob/develop/README.md)
