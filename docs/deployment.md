# 모두타 도시별 배포 전략 초안

> 초기 설계 기록입니다. 아래 4개 노드 그룹, API Gateway·VPC Link, Helm 배포안은 현행 구성이 아닙니다. 현재는 [v3 폴더 구조](infra-v3.md)와 [공유 내부 ALB · Kustomize 구성](../kubernetes/ingress/README.md)을 따릅니다. Helm은 기존 관리자 웹 차트 검증에만 사용합니다.

서비스 담당자는 **서비스 저장소**에서 코드를 바꾸고 배포할 이미지를 만든다. **`MoDuTa/infra`는 공통 Config 저장소**로, 각 도시·서비스가 사용할 이미지 태그를 관리한다. 실제 배포를 연결한 뒤에는 팀이 `infra/develop → main` PR에서 배포할 변경 전체를 승인하고, Argo CD가 `infra/main`의 설정을 EKS에 동기화한다.

## 현재 GitHub에서 검증하는 범위

- 서울·대전 공용 관리자 웹 차트는 Deployment 1개와 ClusterIP Service를 렌더링한다. 기본값은 Pod 1개와 검증용 이미지 `example.invalid/moduta/admin-web:validation-only`다. [admin-web 차트](../charts/admin-web) · [기본값](../charts/admin-web/values.yaml)
- 차트 또는 Helm 워크플로를 바꾸는 `develop`·`main` 대상 PR은 `helm lint --strict`와 `helm template`을 실행한다. 덮어쓴 이미지 태그가 Deployment에 들어가는지, Service가 해당 Pod의 3000번 포트를 가리키는지 검사한다. [Helm 검증 워크플로](../.github/workflows/admin-web-helm.yml)
- 관리자 웹 저장소의 CI는 Next.js 빌드를 검사하고, PR에서는 Docker 이미지를 빌드해 컨테이너의 `GET /` 응답을 확인한다. ECR 발행, 도시별 운영 values, Argo CD와 EKS 연결은 후속 작업이다. [admin-web CI](https://github.com/MoDuTa/admin-web/blob/develop/.github/workflows/ci.yml)

## 실제 배포 때 연결할 구성

### 한 EKS 클러스터의 배치

서울·대전은 서비스 대상 지자체다. 한 AWS 리전의 EKS 클러스터에서 네 EC2 노드 그룹을 나누고, 가용 영역(AZ) 두 곳을 사용한다.

| EC2 노드 그룹 | 워커 수 | 배치할 워크로드와 Pod 수 |
| --- | --- | --- |
| 서울 백엔드 | 기본 2대, 자동 확장 설계 예시 최소 2대·최대 4대 | 서울 대여 2 + 서울 반납 2 = 4개 |
| 대전 백엔드 | 2대 | 대전 대여 2 + 대전 반납 2 = 4개 |
| 공용 AI | 두 AZ에 총 2대 | `seoul-predict` 2 + `daejeon-predict` 2 = 4개. 각 서비스는 S3에서 해당 도시 모델을 읽는다. |
| 플랫폼 | 미정 | Prometheus, Grafana, Cluster Autoscaler는 각각 대상 EKS의 플랫폼 워커에 배치한다. 구성 요소별 복제 수는 미정이다. |

대여·반납은 두 도시 합계 **8개 Pod**다. AI 4개를 더하면 복제 수를 정한 워크로드는 **12개 Pod**다. 백엔드 기능 17개 중 대여·반납 외 기능은 배포 단위와 복제 수를 별도로 정한다.

**Argo CD의 설치 위치는 미정이다.** 현재 아키텍처 그림은 배포 대상 EKS 내부의 플랫폼 워커에 두는 안을 보여 준다. 12월 4일 멘토링에서는 관리 대상 클러스터 외부에 두는 안이 제안됐다. 어느 위치에 설치하든 Argo CD는 `infra/main`을 읽어 배포 설정을 대상 EKS에 동기화한다.

| 제어할 대상 | 설정 위치와 역할 |
| --- | --- |
| 워커 선택 | EKS 노드 그룹에 도시·역할 라벨을 붙인다. Helm이 생성하는 Deployment의 `spec.template.spec.nodeSelector`로 서울·대전 백엔드는 해당 도시 그룹을, 예측 서비스는 공용 AI 그룹을, Prometheus·Grafana·Cluster Autoscaler는 플랫폼 그룹을 선택한다. |
| AZ 분산 | 대상 노드 그룹의 두 AZ에 배치 가능한 용량을 확보한다. 대여·반납·예측 서비스의 `topologySpreadConstraints`에 도시·서비스별 `labelSelector`, `topologyKey: topology.kubernetes.io/zone`, `maxSkew: 1`, `whenUnsatisfiable: DoNotSchedule`을 설정한다. |
| Pod 수와 자원 | 도시·서비스별 Helm values로 Deployment의 `spec.replicas`와 컨테이너의 `resources.requests.cpu`·`resources.requests.memory`를 설정한다. 스케줄러는 이 요청량을 기준으로 여유가 있는 워커를 선택한다. |
| EC2 워커 수 | 서울 EKS 노드 그룹의 `scalingConfig`에 초기 `desiredSize=2`, 설계 예시 `minSize=2`·`maxSize=4`를 둔다. Cluster Autoscaler는 이 범위에서 워커 수를 조절한다. |

**롤링 업데이트의 AZ 분산.** 도시·서비스 라벨만으로 기존 Pod와 새 Pod를 함께 세면, 기존 Pod가 종료된 뒤 새 복제본 2개가 같은 AZ에 남을 수 있다. 위 분산 조건에 `matchLabelKeys: [pod-template-hash]`를 추가해 같은 ReplicaSet의 Pod끼리 분산하는 안을 제안한다. 이 기능은 Kubernetes v1.27부터 베타로 기본 활성화됐다. 팀 EKS 버전은 미정이므로 선정한 버전에서 필드를 지원하고 `MatchLabelKeysInPodTopologySpread`가 활성화돼 있는지 확인한 뒤 적용한다. [Kubernetes Pod 분산 제약 공식 문서](https://kubernetes.io/docs/concepts/scheduling-eviction/topology-spread-constraints/#spread-constraint-definition)

### 요청 경로와 데이터

- **API 요청**은 CloudFront → API Gateway → VPC Link → 내부 ALB → 대상 도시의 서비스 순서로 전달한다. 요청에서 도시를 식별하는 방법과 라우팅 규칙은 미정이다.
- **페이지 요청**은 CloudFront → Next.js SSR 서버로 전달한다. SSR 서버가 데이터를 조회할 때는 API Gateway를 호출해 같은 내부 API 경로를 따른다. Next.js 서버의 호스팅 위치는 미정이다.
- **데이터**는 RDS에 업무 데이터를, ElastiCache에 대여소 현황 캐시를, S3에 도시별 AI 모델 파일을 둔다.
- **Kafka 브로커**는 전용 EC2에서 운영하는 안과 Kubernetes에서 운영하는 안을 함께 검토한다. 브로커의 최종 배치 위치는 수정 아키텍처 검토 때 결정한다.
- **시민·기사 네이티브 앱**의 빌드와 배포는 각 앱 저장소가 담당한다.

## GitOps 변경과 배포 승인

1. 서비스 저장소에서 작업 브랜치 → `develop`은 Squash로, `develop` → `main`은 Merge commit으로 합친다. 서비스 `main` 머지 후 GitHub Actions가 테스트·빌드하고, 성공한 커밋의 SHA를 이미지 태그로 사용해 ECR에 발행한다.
2. `infra/develop`에서 작업 브랜치를 만들고 **대상 도시·서비스의 values에서 `image.tag`만** 새 SHA로 바꾸는 PR을 연다. 팀 리뷰 후 `develop`에 Squash merge한다.
3. **배포 승인 시점은 `infra/develop → main` PR 리뷰다.** PR 본문에 **대상 도시·서비스, 이전/신규 태그, 함께 반영되는 변경, 확인 방법**을 적는다. 리뷰어는 `main`과의 전체 diff를 보고 배포 범위를 확인한다. 작성자 외 승인권자 1명 이상의 승인, 리뷰 대화 해결, 필수 검사 통과 후 Merge commit으로 반영한다. [팀 협업 규칙](https://github.com/MoDuTa/.github/blob/main/CONTRIBUTING.md)
4. Argo CD가 `infra/main`을 EKS에 동기화하면 EKS 워커가 ECR에서 지정된 태그의 이미지를 pull해 Pod를 실행한다.

**서울 대여 API만 v2로 올리는 예시.** 공통 Helm 템플릿 경로로 `charts/backend/templates/deployment.yaml`을 제안한다. 아래 values 경로도 제안이며, v1·v2는 실제 배포에서 사용할 커밋 SHA 태그를 읽기 쉽게 쓴 표기다.

| 도시 | 서비스 | values 경로 예시 | 이전 태그 | 배포 후 태그 |
| --- | --- | --- | --- | --- |
| 서울 | 대여 API | `values/seoul/rental.yaml` | v1 | **v2** |
| 서울 | 반납 API | `values/seoul/return.yaml` | v1 | v1 |
| 대전 | 대여 API | `values/daejeon/rental.yaml` | v1 | v1 |
| 대전 | 반납 API | `values/daejeon/return.yaml` | v1 | v1 |

**배포 완료 확인(향후 운영 시).** Argo CD가 승인한 `infra/main` 커밋에 `Synced`인지, 대상 Deployment의 Pod가 지정한 수만큼 `Ready`인지 확인한다. 대여·반납·예측 서비스는 두 AZ에 배치 가능한 용량이 있는 상태에서 롤아웃이 끝나면, 새 ReplicaSet에 속한 `Ready` Pod 2개와 각 Pod가 실행 중인 노드를 조회한다. 노드의 `topology.kubernetes.io/zone` 라벨로 두 AZ에 1개씩 배치됐는지 확인한 뒤, 해당 도시 API를 실제로 호출해 기대한 응답을 확인한다.

**장애 원인별 복구(향후 운영 시).** 장애 원인에 따라 작업 PR에서 되돌릴 범위를 정한다.

- **이미지**가 원인이면 대상 도시·서비스의 `image.tag`만 직전 정상 SHA로 되돌린다.
- **Helm 차트나 values**가 원인이면 장애를 일으킨 설정 변경을 되돌린다. 공통 차트는 먼저 해당 차트를 사용하는 도시·서비스를 파악하고, 어느 배포의 렌더링 결과가 달라지는지 확인한다.

작업 PR을 `infra/develop`에 Squash merge한 다음 `develop → main` 복구 PR을 연다. 승인 전에 **`main` 대비 전체 diff**를 확인하고 복구에 필요한 변경만 포함됐을 때 Merge commit으로 반영한다. 서울 대여 API를 복구하려는데 대전 반납 API의 미배포 변경도 포함돼 있으면 머지를 보류한다. 복구 후에는 Argo CD가 복구 커밋에 동기화됐는지, 영향받은 서비스의 Pod가 `Ready`인지, 해당 도시 API가 실제 요청에 기대한 응답을 주는지 확인한다.

## 배포 전 팀이 결정할 항목

- **배치와 용량** — 나머지 백엔드 기능의 배포 단위·복제 수, 플랫폼 워커 수·구성 요소별 복제 수, EC2 인스턴스 사양, 서비스별 CPU·메모리 요청량, HPA 적용 여부와 기준, 서울 워커 확장 범위의 최종값
- **트래픽** — Next.js SSR 호스팅 위치, 도시 식별 방식과 API 라우팅 규칙
- **저장소** — 공통 차트·도시별 values의 최종 경로
- **운영 구성** — 수정 아키텍처 검토 때 Argo CD의 설치 위치(대상 EKS 내부 플랫폼 워커 또는 클러스터 외부)와 Kafka 브로커의 최종 배치 위치(전용 EC2 또는 Kubernetes)를 결정한다.
- **장애 서비스 단독 롤백** — 운영 배포 전에 팀이 절차에 합의하고 다음 시나리오로 검증한다. 대전 반납 API 변경이 `develop`에서 대기 중일 때 서울 대여 API만 직전 정상 버전으로 복구하고 대전 운영 버전은 유지한다. 현재 배포 규칙은 `develop → main`만 허용한다. `main`에서 복구 브랜치를 만들어 배포한 뒤 `develop`에 동기화하는 방식은 규칙 변경에 대한 팀 합의가 필요한 후보다.
