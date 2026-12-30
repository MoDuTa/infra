# 서비스별 GitOps 배포와 복구

승인한 `MoDuTa/infra`의 `main`만 실행 기준으로 삼는다. 개발 PR은 렌더링과 복구 연습까지 진행한다. **현재 자동 등록·동기화·발행은 꺼져 있다.** `main`에 아직 운영 구성이 없다면 최초 도입 PR에서 비활성 상태만 검토한다. `develop`이나 PR 브랜치를 임시 동기화 대상으로 쓰지 않는다.

[기준 아키텍처](../README.md) · [서비스 목록](../docs/service-inventory.md) · [지자체 수명 주기](../docs/deployment-decision.md) · [실환경 체크리스트](../docs/infra-implementation-checklist.md)

## 플랫폼 시계열

[Prometheus·Grafana](../docs/monitoring-prometheus-grafana.md)는 기존 monitoring을 공유하고 moduta-metrics 프로젝트만 사용한다. 업무 승격·최초 기동 대상에서 제외한다. 설치 전에 Secret, 네트워크, 이전 승인 SHA와 템플릿을 확인한다.

## 독립 플랫폼 추적

[Zipkin 검토본](../docs/monitoring-zipkin.md)은 별도 프로젝트와 monitoring 전용 경로를 사용한다. 플랫폼 담당자가 Namespace를 따로 준비하고 승인한 main SHA의 Application만 수동 검토한다. 업무 앱 27개, DB 25개, 최초 기동·FULL 판정, 승인 및 복구 JSON은 그대로 유지한다. 업무 릴리스 명령으로 Zipkin을 등록하거나 복구하지 않는다.

## 로컬 검사

저장소 최상위에서 Python 3.11, Git, kubectl 1.36.1(내장 Kustomize 5.8.1), 공식 gh를 사용한다. 개인 인증을 확인한 뒤 공개 스키마만 준비한다. 검사 자체는 클러스터, AWS, GitHub 쓰기 권한, 토큰 발급과 무관하다. 기존 `origin/main`과 `origin/develop` 참조가 필요하다.

```sh
work="$(mktemp -d)"
python3 -m venv "$work/venv"
export PATH="$work/venv/bin:$PATH"
python3 -m pip install -r scripts/requirements-alb.txt
export ALB_SCHEMA_DIR="$work/openapi" GITOPS_SCHEMA_DIR="$work/argocd"
export VAULT_CHART_DIR="$work/vault"
python3 scripts/alb_schema.py --fetch
./scripts/fetch-argocd.sh
./scripts/fetch-vault.sh
./scripts/check-gitops.sh
```

[Vault 공급 후보](../docs/vault.md)는 별도 플랫폼 관리 범위다. 같은 검사에서 고정 차트와 CRD, 승인 전 Kustomize 사본, 교체·회수 모의 시험도 실행한다. 합성 결과로 운영 승인이나 `prepared.secretsVerified`를 변경하지 않는다.

[스키마 준비](../scripts/fetch-argocd.sh)는 버전과 SHA-256을 고정한다. 기존 파일이 있으면 새 디렉터리를 쓴다. [검증기](../scripts/gitops/manifests.py)는 로컬 스키마와 제한된 파일 목록, 참조, 모드, 서비스별 소유권과 실제 Kustomize 출력을 대조한다. GitOps 경로에 심볼릭 링크·원격 참조·생성 플러그인·중복 키·빈 출력·미등록 경로를 허용하지 않는다. 서비스 구성을 확장할 때는 [선언한 계약](../scripts/gitops/catalog.py)과 YAML, 거부 사례를 같이 검토한다.

[CI](../.github/workflows/infra-ci.yml)의 `GitOps / Validation`은 실제 병합 시험 커밋의 두 부모와 PR HEAD를 확인한다. 기존 경로는 전후 출력을, 신규 도입은 모든 Application과 이름·경로·목적지 연결을 검사한다. 문서만 바뀌면 배포 차이를 요구하지 않는다. 승인·승격은 PR 전체 파일과 `main` 기준으로 검사한다. 로컬 `validate`는 작업 디렉터리의 관리 대상 파일을 검사하며 전체 PR 승인과 병합 가능 여부를 보증하지 않는다.

## 등록과 실행 단위

| 배치 | 실제 소스 경로 | 네임스페이스 | 버전 선택 |
| --- | --- | --- | --- |
| 중앙 백엔드 12종과 관리자 웹 | [common](../kubernetes/common/) 아래 각 모듈 | `central` | 13개 Application |
| 서울 7종 | [seoul](../kubernetes/overlays/seoul/) 아래 각 모듈 | `region-001` | 서울 overlay |
| 대전 7종 | [daejeon](../kubernetes/overlays/daejeon/) 아래 각 모듈 | `region-002` | 대전 overlay |

백엔드 19개 이미지로 26개 배포 단위와 복제본 52개를 구성한다. 웹은 별도 2개다. `rental-central`과 `rental-regional`은 다른 이미지이며 서비스 DNS 이름은 각 네임스페이스의 `rental`이다. 지역 [base](../kubernetes/base/)와 `runtime`은 단독 배포하지 않는다. `build.invalid`는 변환 전 논리 이름이다. 승인된 경로에서만 배포와 필요한 Job에 동일한 `URI:전체SHA@sha256:…`를 넣는다. [출시 기록](releases.json), [사전 승인](approval.json), [Gateway 경로](../kubernetes/common/gateway/routes.yaml), [AI 버전](../kubernetes/ai/versions.json)은 처음에 모두 빈 객체다.

- [AppProject](projects/) 3개가 지정 저장소와 클러스터·네임스페이스 한 곳씩만 허용한다. 클러스터 리소스를 허용하지 않는다. 업무 리소스는 Deployment, Service, Job, 중앙의 ConfigMap으로 제한한다. [Application](apps/) 27개는 `.yaml.in` 검토본이다. 상위 폴더를 일괄 등록하지 않는다. 공유 리소스 충돌을 거부하며 자동 prune, self-heal, 빈 출력 허용, 삭제 finalizer를 사용하지 않는다.
- 중앙·서울·대전 워커는 각각 `moduta.io/role`에 `central`, `seoul`, `daejeon`을 사용한다. 현재 taint가 없어 별도 toleration을 넣지 않는다. 지역 번호 001·002는 예시다. 실제 등록 번호가 다르면 번호, 네임스페이스, 경로, 구독과 승인표를 함께 고쳐 재검증한다. 지역 Pod와 Job만 `MODUTA_TENANT_ID`를 받고 중앙 구독자 billing, mileage, notification, simulator, statistics, tenant, rental-central은 `MODUTA_TENANTS`를 받는다.
- [내부 ALB](../kubernetes/ingress/README.md)는 `/api`를 유지해 Gateway 8080으로 보내고 웹은 Service 80에서 컨테이너 3000으로 연결한다. 두 Gateway 모두 선두 `/api`를 한 번만 제거해야 한다. 권한과 `X-Tenant-ID` 불일치 403, 외부 단말 경로 차단과 내부 단말 통신을 확인한다. `/etc/moduta/routes/routes.yaml` 마운트는 [지역별 상태](../docs/gateway-regions.md)를 전달한다. 주소는 Gateway가 생성한다. [백엔드 Gateway 설정](https://github.com/MoDuTa/backend/blob/a6c567666926643e055b50d196b8122a31cadf8a/gateway/src/main/resources/application.yaml)은 `classpath:routes.yaml`을 가져온다. 마운트만으로 외부 파일 로딩이 입증되지 않는다. 실제 파일의 로딩 순서와 적용값, 양쪽 Gateway의 지역·중앙 응답을 확인할 때까지 `routesConfirmed`를 부여하지 않는다. 경로 변경은 ConfigMap 이름과 Pod 참조를 함께 변경해 순차 기동을 유도한다. 병행 중인 이전 ConfigMap은 자동 삭제하지 않는다.
- Gateway의 AZ 분산은 선호 조건이다. 중앙 워커 1대일 때 장애 시험을 생략한다. 부하 시험은 중앙 워커와 Ready Gateway가 서로 다른 두 AZ에 실제로 배치된 뒤 진행한다. 리소스 요청량·한도와 HPA는 실측 후 승인한다. 지금은 복제본 2개, `maxUnavailable=0`, `maxSurge=1`, startup·readiness·liveness, 종료 전 5초 대기와 90초 종료 유예가 기본이다. 실제 종료 시간, ALB 등록 해제와 소비자 처리 완료를 확인한다.

## 승인 후 최초 기동

1. 교육기관 서울 demo만 대상으로 한다. sandbox는 로컬 전용이며 개인 프리티어를 사용하지 않는다. 실제 계정·리전·비용·EKS 1.36·노드 그룹과 사설 통신을 승인받는다. `node_data_access = {}`와 `github_ecr_publisher = null`에서 시작한다. 이미지 pull, 데이터 접근, GitHub 발행 역할을 별도 관리한다.
2. [Argo CD의 지원 버전](https://argo-cd.readthedocs.io/en/stable/operator-manual/installation/#tested-versions)과 [v3.6.7 배포 파일](https://github.com/argoproj/argo-cd/tree/v3.6.7/manifests)을 확인한다. 플랫폼 관리자가 격리된 `argocd` 네임스페이스와 해당 릴리스의 CRD 전체를 별도 검토·준비한다. `platform` 명령은 해시를 확인한 `namespace-install.yaml`의 7개 워크로드에 플랫폼 워커 조건을 넣은 검토본을 만든다. 검사용 CRD 두 개만으로 플랫폼 설치를 완료할 수 없다. 설치·업그레이드·삭제 권한은 업무 프로젝트에 주지 않는다.
3. 저장소는 읽기 전용 자격으로 연결하고 키·토큰·TLS 재료는 외부에서 공급한다. 공개 노출, 기본 관리자 상시 사용, 임의 저장소·클러스터·프로젝트 등록을 막는다. 네임스페이스별 최소 권한, 운영자 접근과 로그, 서버 측 정책, 컨트롤러 권한과 실제 Kustomize 버전을 확인한다. [RBAC](https://argo-cd.readthedocs.io/en/stable/operator-manual/rbac/)로 일반 사용자에게 수정·강제 동기화·override·선택 동기화 권한을 주지 않는다. `enabled: false`만으로 수동 동기화를 막을 수 없다.
4. `register --unit seoul/rental-regional`처럼 한 단위의 프로젝트와 자동 동기화가 꺼진 Application부터 검토한다. 서비스 네임스페이스와 ServiceAccount·Secret을 선행 준비한다. 추적을 끈 경우에도 인프라팀은 [승인 지역 생성·라벨 대조](../docs/monitoring-zipkin.md#인프라팀-승인-절차)를 지역 서비스 준비 전에 마친다. 관리자 웹과 Gateway는 **네임스페이스 준비 및 readiness gate 라벨 → Service만 전체 동기화 → Ingress → TargetGroupBinding → Pod** 순서다. `elbv2.k8s.aws/pod-readiness-gate-inject=enabled`와 webhook을 확인한다. 기존 테스트 fixture와 Helm 차트, Controller와 Ingress를 업무 Application에 넣지 않는다.
5. 등록 기록, 접근 권한, 실제 이미지, 가용 용량과 아래 승인 절차를 확인한 뒤 `register --unit … --enable`로 같은 Application의 자동 동기화 검토본을 만든다. [자동 동기화](https://argo-cd.readthedocs.io/en/stable/user-guide/auto_sync/)는 승인된 `main`의 변경에만 허용한다. 등록과 권한 설정은 플랫폼 담당자가 별도로 수행한다. 로컬 도구는 파일만 출력한다. 현재 도구는 최초 등록 절차만 지원한다. 철거 이후 재등록은 [별도 검토와 승인](../docs/deployment-decision.md#중단-작업의-종료와-다시-시작하는-조건)이 필요하다.

### 최초 기동과 전체 운영

독립 발급자는 첫 기동 전에 승인된 전체 서비스 ID 목록과 지자체별 검증 유형을 `installation.services`, `installation.verificationTypes`에 기록하고 `installationPin`으로 해시를 고정한다. 서울·대전 모두 배포하면 중앙 백엔드 12개와 관리자 웹 1개, 두 지역 각 7개로 총 27개다. [서울 미배포 모의 시험](../scripts/gitops/test_initial_roster.py)에서는 등록 취소와 전체 미배포 증빙을 확인한 뒤 서울을 `NEVER_DEPLOYED`로 분류한다. 이 경우 승인 대상은 중앙 13개와 대전 7개이고 구독 지역은 대전뿐이다. 서울의 배포나 Rental 검증 차수를 만들지 않는다. 가동 중인 서비스만 보고 승인 목록을 줄일 수 없다.

외부 검증자가 `startup`에 단계 `phase`, 현행 인프라 SHA `revision`, 기동 대상이 반영된 단위 ID 목록 `operating`(정렬·중복 없음), 최초 전체 운영 SHA `firstFull`을 발급한다. `prepare`에는 현재 기준을, `judge`와 `verify`에는 새 revision의 기준을 공급한다. 발급자는 전체 운영 진입 기록을 영속 보존한다. `bootstrap`은 등록 권한이며 응답 검사 범위를 정하지 않는다.

- `STARTING`은 `firstFull=null`인 최초 기동 기간이다. 빈 출시·이력·목록에서 서울 Rental 하나를 기동하면 새 Pod의 `seoul` 응답이 필요하다. 웹을 추가하면 `seoul`과 `web`이 모두 필요하다. 대전 Rental은 `daejeon`, 그 밖의 업무 서비스는 `seoul/bike`처럼 단위 ID를 쓴다. 기본 경로라면 서울·대전 Rental을 먼저 기동한다. 중앙 경로를 쓰는 번호는 중앙 Rental까지 확인한다. 대상의 기동 목록·정상 이력·이미지와 Service·네트워크·실행 준비를 대조한 뒤 Gateway 두 대에서 각각 두 번호를 검사한다. 이미 성공한 서비스의 일반 버전 교체는 보류한다.
- `FULL`은 최초 승인 목록 중 철거 완료 지역을 제외한 모든 단위가 갖춰진 단계다. `firstFull`을 기록하고 이후 부분 기동으로 강등하지 않는다. 웹, 운영 지역별 Rental, Gateway 두 대의 응답을 유지한다. 관리 대상 이미지와 각 단위의 최신 출시 이력, 승인 목록이 일치해야 한다. 철거 기록으로 제외한 단위는 다시 기동하지 않는다.
- 단계나 이력의 누락·충돌, 기동 대상이나 기존 서비스의 증빙 누락은 종료 코드 2다. 첫 기동 실패에는 이전 정상 버전이 없어 복구 패치를 생성하지 않는다.

#### 첫 기동 실패를 원래 적용 SHA에서 다시 시도할 때

1. 검증자는 종료된 최초 실패와 Pod·Job·로그, 원인과 조치, 이전 실행이 더는 진행되지 않음을 확인한다. 해당 단위에 성공 이력이 없고 최초 기동 중일 때만 허용한다. 자동 재시도는 켜지 않는다.
2. 원래 승인이 만료됐다면 승인표만 별도로 갱신하고 `main`과 `develop`의 전체 트리가 일치하는지 확인한다. 원래 적용 SHA와 현재 승인 SHA가 다르면 아래 승인 갱신 절차에 따라 독립 발급자가 최신 실패에 대한 `renewal`을 발급한다. 실행 설정·이미지·작업 번호·스키마 변경이나 승인 철회가 있으면 중단한다.
3. 독립 발급자가 `manualRetry`에 [실패 식별 정보](../scripts/gitops/ledger.py)의 `failure_pin`, 다음 `attempt`, `reviewed=true`, `previousTerminated=true`, 발급·만료 시각을 기록한다. 재승인 시 두 증빙은 같은 실패 관측과 최신 승인 SHA·트리·잠금에 묶는다. `retry --input 실패관측.json`은 원본 실패와 권한을 다시 대조해 다음 번호만 확인한다. 운영자가 원래 적용 SHA로 승인된 전체 동기화를 한 번만 수행한다.
4. 원래 `deploymentId`·적용 SHA를 유지하고 시도만 증가시킨다. 첫 관측은 SHA, 이후는 `SHA/2`, `SHA/3`처럼 별도 보관한다. `retryOf`와 당시 승인 `permission`, 재승인한 경우 해당 `renewal`, 시각 `observedAt`과 승인 당시의 `tree`·`lease`를 이력에 남긴다. 해당 시도의 전체 관측과 DB 단위의 새 Job UID로 `judge`를 다시 실행한다. 성공하면 검증자가 종결 증빙을 발급한다. 반복 실패 시 최신 실패에 대한 새 승인 없이 재시도하지 않는다.

#### 최초 기동 시 기존 ReplicaSet 재개 판정

최초 기동 중 Pod가 기한 안에 준비되지 않았더라도 그 ReplicaSet(RS)의 Pod가 나중에 정상화될 수 있다. 수동 재시도 승인 시점은 `STARTING`이어야 한다. 실행 후에는 외부 수집기가 남긴 실제 이력에 따라 다음처럼 구분한다.

| 컨트롤러 단계 | 선택 조건 |
| --- | --- |
| `PreSync` | Flyway가 실패하거나 시간을 초과해 이번 Sync가 시작되지 않았다. 이번 RS·Pod는 없다. 이 기록을 건너뛰어 더 오래된 RS를 재개할 수 없다. |
| `Rollout` | 실제 새 RS가 생성됐다. 최초 PreSync 실패 뒤 처음 RS가 생긴 경우도 포함한다. 기존 RS가 있었다면 새 UID와 증가한 세대·rollout revision이 필요하다. |
| `Resumed` | 성공 이력이 없는 이미지의 승인된 수동 재시도다. 직전 실패가 관측한 RS를 그대로 사용하며 직전과 rollout revision이 같고 세대는 감소하지 않는다. `observedGeneration`은 현재 세대와 일치한다. 배포 동작은 `deploy`를 유지한다. |
| `Reactivated` | 정상 기동 이후 다른 버전을 거쳐 예전 RS를 일반 배포에서 다시 활성화한다. 세대·rollout revision 진전과 새 Pod 관측이 필요하다. |
| `Retained` · `Reused` | [기존 RS 복구](#기존-replicaset을-유지한-복구)에서 각각 PreSync 중단 뒤 정상 RS 유지와 롤아웃 실패 뒤 직전 정상 RS 재사용을 뜻한다. |

1. **생성 이력과 관측 보존**　최초 기동 실패와 재개 시도마다 `controllers[단위 ID]`에 적용 SHA, 배포 ID, 시도 번호, 시각, 단계, Job, 구독, RS, Deployment 상태, Pod UID 목록 및 해당 시도의 관측 원본 `report`를 보관한다. 원본 해시를 독립적인 `observations`와 대조한다. 최초 생성 `Rollout`은 하나여야 하며 이후 연속된 재개마다 바로 앞 실패와 `retryOf`·승인·관측을 확인한다. UID, 생성 시각과 원래 revision, 대상·네임스페이스, Deployment 이름과 소유자 UID, 템플릿 해시, 이미지 digest가 일치해야 한다. 원본이 없으면 추정하지 말고 보류한다.
2. **현재 응답 확인**　재개한 Pod와 각 응답 시도의 `sample`에 `[deploymentId, attempt, issued]`를 기록한다. 살아남은 Pod의 UID를 유지해도 이번에 관측한 사실을 확인해야 한다. 전체 동기화 종료, 정상 상태, 해당 RS 소속 두 Pod의 서로 다른 UID·역할·digest·Ready·응답과 필수 서비스의 응답을 모두 확인한다. Gateway는 두 Pod와 두 번호를 검사한다. 첫 Pod 정체, 이전 응답 재제출, 조회 누락은 정상으로 기록하지 않는다.
3. **Job과 종료 확인**　DB 단위는 같은 RS여도 시도마다 새 UID의 Flyway PreSync Job이 먼저 성공해야 한다. 대상·네임스페이스·revision·digest와 실행 결과를 대조한다. 비DB 단위에는 Job을 허용하지 않는다. 실패가 반복되면 최신 실패에 새 승인을 받아야 한다. 성공 시에도 독립 검증자가 `resolution`을 등록할 때까지 다음 일반 배포를 보류한다. DB 복구 시 기존 Flyway 억제 규칙은 유지한다.
4. **첫 정상 기준 확정**　마지막 단위 재개 성공 시에는 이미 `FULL`일 수 있다. 최초 승인한 실제 대상과 `firstFull`의 적용 SHA, `firstFullKey`의 시도 번호를 확인한다. 승인표가 갱신돼도 적용 SHA는 유지한다. 재개가 첫 성공이면 아래 기준 이력 발급과 이후 복구에서도 같은 증빙을 확인한다. 과거 승인은 당시 관측 시각으로, 현재 승인과 관측은 현재 유효기간으로 검사한다.

[재개 거절 사례](../scripts/gitops/test_resumed.py)와 [27개 연속 기동](../scripts/gitops/test_sequences.py)은 로컬 모의 시험이다. 외부 증빙 수집기의 실제 연동, 클러스터의 Pod·RS 상태와 Flyway 실행, Gateway 실통신은 운영 승인 후 별도로 확인한다.

### 첫 경로와 공통 설정의 정상 이력

1. 독립 운영 검증자는 기동 전 승인한 원본 `initialRoutes`와 `initialBases`를 보관한다. Gateway 최초 적용 때 두 Pod에서 번호별 실제 조회를 확인한다. 각 지역 서비스는 해당 이미지 적용 시점의 종료 유예 시간과 Job 성공을 기록한다. 기동 중에는 아직 검증 이력이 없는 설정을 바꿀 수 없다.
2. 최초 승인된 서비스의 첫 정상 판정이 모두 끝나면 발급자가 최초 `FULL` 시점에 한 번 대조한다. 단위별 원본 이미지 승인, 실제 적용한 Git SHA, 렌더링한 템플릿, 정상 관측 해시, 컨트롤러와 발행 기록을 확인한다. 기동 도중 다른 버전이 섞이거나 최초 관측이 만료되면 중단한다. Git 기본값·요청자 입력·단계 표시만으로 이력을 만들지 않는다. 단위별 첫 검증 성공의 `deploymentId`·적용 SHA·시도 번호와 컨트롤러 기록을 연결한다. 앞선 실패는 보존하며 `firstFullKey`로 마지막 성공 관측을 고정한다. 설정과 직접 연결되지 않은 서비스도 빠짐없이 최초 정상 이력과 관측 및 컨트롤러 해시를 `installationEvidence`로 묶는다. 9개 기준 이력이 발급되기 전에는 버전 교체를 보류한다.
3. 경로 2개와 지역 공통 설정 7개에 각각 `history`의 첫 기록으로 `action=baseline`, `seq=1`, `revision=firstFull`을 발급한다. `origin`에 키와 원본 값, 최초 전체 관측 해시, 발급·만료 시각, 대상별 실제 적용 SHA와 관측·컨트롤러·템플릿 해시를 담는다. 경로는 두 Gateway의 번호별 응답을 최초 승인 유형으로 재검증한다. 서울 미배포 시 지역 요청의 410과 중앙 Rental이 실제 처리한 상세 요청의 409 `RNT_DETAIL_NOT_SWITCHED`를 두 Pod에서 모두 확인한다. 공통 설정에는 최초 승인한 지역 서비스별 적용 시간(초)만 포함한다. 발급자는 `configurationProofs[키]`에 원본 증빙 해시를 별도 보관한다. 이 절차로 추가 배포나 Job을 기록하지 않는다.
4. 후속 배포·롤백·복구 검증·철거 경로 변경 시 최초 승인과 전체 증빙 및 유효 기간을 다시 대조한다. 누락, 다른 대상의 증빙, 중복·재사용, 만료, 승인된 지역의 관측 부족은 코드 2로 보류한다. 발급자가 보존한 원본을 재검증한 뒤 다시 준비한다. 기존 이력에 새 최초 기록을 덧붙이지 않는다. 첫 이미지 실패에는 복구 대상이 없다. 검증한 설정을 처음 바꾸다가 실패했다면 최초 이력을 복구 대상으로 삼을 수 있다.

[빈 상태부터 순차 기동하는 모의 시험](../scripts/gitops/test_startup_history.py)은 매번 준비·재검사·기동·판정 결과를 이어받아 `rehearsal.issue_baselines`를 명시적으로 호출한다. 첫 경로·공통 설정의 개별 변경과 순차 변경, 실패 후 별도 검증까지 확인한다. 이 발급 함수는 모의 환경에서만 작동한다. [연속 회귀 시험](../scripts/gitops/test_sequences.py)은 정상 기동과 최초 실패 후 수동 재시도에서 모두 첫 설정 변경 실패와 복구 검증까지 이어 간다.

## 발행 확인과 승격

[백엔드](https://github.com/MoDuTa/backend/pull/57), [관리자 웹](https://github.com/MoDuTa/admin-web/pull/11), [AI](https://github.com/MoDuTa/ai-backend/pull/80)의 11차 구현은 각자 빌드·발행을 담당한다. 현재 세 저장소의 승인 계정과 대상 매핑이 비어 있으므로 실제 이미지를 선택할 수 없다. [인프라 승인 절차](../terraform/modules/github-oidc-ecr/README.md)를 먼저 따른다.

1. 원본 저장소의 보호된 `refs/heads/main` Push, 워크플로 실행 ID·시도·생산 아티팩트와 만료, 발행 단계의 성공, 요청 대상 전부의 완료, linux/amd64 이미지 매니페스트 digest와 불변 ECR 태그를 대조한다. 빌드만 성공하거나 발행 생략·일부 성공·기한 만료·출처 불명인 결과는 거부한다. 재시도 때도 원본 실행 증빙과 실제 가용성을 확인한다. 서비스 키는 모듈명에서 추정하지 않는다.
2. 독립 검증자가 신뢰한 결과를 [입력 규격](../scripts/gitops/policy.py)의 `repository, ref, protected, result, target, run, platform, sha, digest, uri, requested, published`로 정규화한다. `requested`는 정렬한 고유 대상 목록이다. URI는 승인한 계정의 `ap-northeast-2`, `moduta/demo/<키>` 범위다. 서울과 대전의 같은 모듈은 ECR 키를 공유하고 다른 모듈·저장소는 그 키를 사용할 수 없다. AI의 `average`와 `models`는 현재 서울 로컬 검증용이다. 실제 서비스 바인딩·헬스 엔드포인트·S3 접근·모델 버전 보고가 합의되기 전에는 모의 시험만 허용한다.
3. [CLI](../scripts/gitops/cli.py)의 운영 입력은 로컬에서 갱신한 `origin/main`, `origin/develop`과 검증 주체가 독립 공급하는 `/etc/moduta/gitops/authority.json`이다. macOS에서는 실제 경로 `/private/etc/moduta/gitops/authority.json`을 쓴다. 파일과 상위 경로는 root 소유이고 그룹·기타 쓰기와 심볼릭 링크가 없어야 한다. 요청자가 경로나 인증 데이터를 지정하지 않는다. 신뢰하는 최신 도구 사본에서 실행한다. **외부 증빙 발급자와 쓰기 직렬화가 준비되지 않으면 운영을 시작하지 않는다.** 해시만으로 발급자를 인증할 수 없다.
4. `prepare --input 요청.json --out 저장소밖새경로`가 전체 트리 일치, 발행·이력·준비 상태·연결 예산을 확인하고 파일 단위 패치를 생성한다. 요청은 `key, head, current, next, lease` 다섯 키만 받는다. `head`는 인프라 main 전체 SHA, `current`는 현재 값(최초는 null), `next`는 발행 기록 또는 변경 값, `lease`는 현재 수명 주기 표의 해시다. 출력은 `summary.json`, `change.patch`, `PR.md`다. 임시 사본에 `git apply --check`와 재적용, 전체 렌더링까지 수행한다.
5. 독립 검토자가 먼저 [승인표](approval.json)만 별도 PR로 반영한다. 공개 필드는 `environment, region, account, tenants, issued, expires, approved, publications, availableModels, key, next, delta, rollback`으로 제한한다. `delta`는 파일별 이전·이후 텍스트 쌍의 해시다. `rollback`에는 직전 정상값 `next`와 검토한 역방향 해시 `delta`를 넣는다. 직전 값과 이력이 없는 첫 배포와 역방향 변경을 금지하는 `REMOVED` 적용은 `rollback=null`로 승인한다. 초안은 승격 권한을 부여하지 않는다. PR CI는 보호된 `main`과 후보 트리로 정방향·복구 대상과 두 해시를 직접 계산한다. 두 `recheck`는 같은 계산에 독립 검증 이력과 `summary.json`·실제 패치 대조를 더한다. DB 복구에서는 Flyway를 빼고 중앙 소비자는 현재 승인 구독을 유지한다. 승인 입력과 요청을 한 PR에서 바꾸지 않는다.
6. 별도 승인 반영 뒤 두 브랜치를 갱신하고 새 SHA와 증빙으로 다시 준비한다. 배포와 복구 모두 아래 순서로 진행한다. 보호된 실행자는 매 병합 직전 원격 참조를 갱신하고 실제 병합까지 동일한 쓰기 잠금을 유지한다. PR 자체 검사만으로 운영 권한을 부여하지 않는다.

| 시점 | 명령 | 통과 조건 |
| --- | --- | --- |
| 작업 PR 준비와 `develop` 병합 직전 | `prepare --input 요청.json --out 패치디렉터리` 후 `recheck --input 패치디렉터리` | `origin/main`과 `origin/develop`의 전체 트리가 같다. 사전 승인과 패치 대조까지 성공하면 작업 PR을 Squash Merge한다. |
| `develop → main` 병합 직전 | `recheck --final --input 패치디렉터리` | 최신 `main`에만 승인 패치를 한 번 적용한 예상 트리가 최신 `develop` 전체와 일치한다. 전체 diff와 검사한 두 SHA를 확인한 뒤 Merge Commit으로 반영한다. |

최종 검사는 저장소 밖에서 요청과 패치를 재구성해 렌더링한다. `summary.json`, `change.patch`, 파일별 차이, 직전 정상값·복구 승인, 발행 증빙, 만료·회수, 작업 번호·잠금을 대조한다. GitOps 경로 밖의 변경과 파일 추가·삭제, 실행 비트, 심볼릭 링크도 검사한다. 커밋 SHA가 서로 달라도 트리는 같을 수 있다. 판정 직전 참조나 증빙이 바뀌면 중단한다. `develop`에 다시 적용하거나 사전 검사·`--lab`으로 대체하지 않는다. 관련 없는 변경은 먼저 분리한다.

### 승격 전에 만료 또는 철회된 변경 취소

일반 배포와 복구 모두 `develop`에만 반영된 미실행 변경을 대상으로 한다. `pin.operation`과 `pin.deploymentId`는 실제 요청을 가리킨다. 일반 배포는 `deploy`와 `delta`, 복구는 `restore`와 `rollback.delta`를 사용한다. 복구 취소 시 발급자는 `cancellation.failedAttempt`에 원래 실패한 배포의 [식별자](../scripts/gitops/ledger.py)인 `[deploymentId, 적용 SHA, attempt]`를 기록한다. 이미 소비되거나 실행된 복구 요청은 취소할 수 없다.

복구 변경을 취소하면 실패한 배포의 `main` 트리로 `develop`만 되돌아간다. 이때 DB Job 파일도 원래대로 돌아오지만 동기화하거나 실행하지 않는다. 실패 기록은 미해결 상태로 보존한다. 승인표만 갱신하고 같은 실패 관측에 대한 `renewal`을 받아 복구 패치를 다시 준비한다. 복구 후 별도 `verify`와 종결 증빙이 필요하다.

1. 정상 승인 당시의 심사 기록과 `develop` 반영 시각을 확보한다. 보호된 `main`과 현재 `develop`의 SHA·전체 트리 해시, 승인표 해시, 대상·단위·경로, 정방향과 정확한 역방향 해시를 [cancellation](../scripts/gitops/compare.py)으로 계산해 고정한다. 실행 후 복구와 달리 DB Job을 포함한 원래 파일을 모두 복원한다.
2. 신뢰하는 운영 검증자가 실제 승격·동기화·실행·요청 소비가 없었음을 독립 기록에서 확인한다. 쓰기 잠금 아래 발급한 `cancellation`에 위 `pin`, `previouslyApproved=true`, 유효했던 `admittedAt`, `undeployed=true`, `authorized=true`, 작업 잠금 해시 `lease`, `issued`·`expires`, `reason`(`expired` 또는 `revoked`)을 담는다. 철회 시 유효 시간이 남아 있어도 기존 승격을 중단한다. 배포 여부가 불명확하면 취소하지 않는다.
3. `cancel --out 취소디렉터리`로 패치와 요약을 만든다. 고정한 `develop`을 유일한 부모로 하는 한 커밋에 그 패치만 적용하고 요약의 `MoDuTa-Cancel: <해시>` 행을 넣는다. 취소 PR 대상은 `develop`이다. PR CI는 두 부모와 후보 커밋, 임시 병합 결과 전체를 검사한다. 경로·내용·모드 모두 고정한 `main`과 같아야 한다. 승인표 변경, 부수 파일, 부분 취소, 기준 이동은 거절한다.
4. CI는 실제 미배포·취소 권한을 증명할 수 없다. 운영자가 참조를 갱신하고 병합 직전 `cancel --input 취소디렉터리 --candidate 취소커밋전체SHA`로 원본 승인과 증빙, 잠금, 최신 양쪽 참조를 다시 검사한다. 취소 후 두 전체 트리의 일치를 확인하고 기록을 보존한다. 이후 별도 신규 승인 → 새 SHA로 준비 → 일반 재검사 → `develop` 반영 → 최종 재검사 → 승격 순서로 진행한다. [임시 Git 병합 시험](../scripts/gitops/test_promotion.py)에서 이 절차와 거절 조건을 확인한다.

### 증빙 형식

[재현용 입력 생성기](../scripts/gitops/rehearsal.py)의 `state`, `record`, `sample`은 필드 구조를 보여 준다. 모의 환경의 계정·버전·응답·가용성은 운영에 사용할 수 없다. 운영 데이터는 요청과 분리하고 비밀값을 넣지 않는다.

| 외부 기록 | 필수 내용 |
| --- | --- |
| 대상과 시점 | `environment=demo`, `account`, `region`, `tenants`, `head`, `tree`, 유효 기간 `issued ≤ 현재 UTC Unix 초 < expires` |
| 승인·발행 | `approved`의 키별 허용값 해시·저장소·모듈·목적지·ECR 키, `publications`의 값 해시별 실행·SHA·URI·digest·불변성·가용성·유효 기간 |
| 운영 준비 | `prepared`의 단위별 네트워크·용량·계정·Secret·이전 등록, `db`의 실측 연결 예산, 보호·접근·전체 동기화·직렬화 보장, `inProgress`와 `consumed` |
| 상태와 판정 | `lifecycle`의 지자체별 현재 작업·중단·철거 기록, `history`의 대상별 순서·버전·성공/실패·증빙, `observations`의 적용 SHA와 시도별 관측 해시 |
| 단위별 배포 실체 | `controllers[단위 ID]`에 전체 동기화 시도별 Job, Deployment 상태, ReplicaSet과 Pod UID, 해당 시 구독 목록을 기록한다. 이미지·경로·공통 설정 변경을 단위별 시간순으로 보관한다. |

모든 해시는 UTF-8 JSON을 키 정렬, 공백 없는 구분자, 비ASCII 문자 그대로 직렬화한 뒤 SHA-256으로 구한다. `tree`는 관리 경로의 파일명→본문 표를 사용한다. 전체 Git 트리 동등성도 별도로 확인한다. 값 복제·임의 편집으로 운영 증빙을 만들지 않는다.

## Flyway와 용량

- DB를 쓰는 25개 배포 단위는 업무 Pod에서 Flyway를 끈다. `<서비스>-app`과 `<서비스>-flyway`의 ServiceAccount·Secret, 스키마별 `_app`과 `_flyway` 계정을 구분한다. URL과 비밀번호는 외부 공급이다. `<서비스>-runtime`에는 일반 런타임 설정만 허용하고 Flyway 키, 다른 서비스 자격, 기동 명령 재정의는 거부한다. 내부 토큰 해시는 `<서비스>-hashes`로 읽기 전용 마운트한다. Gateway와 웹에는 DB Job이 없다.
- [전체 동기화 순서](https://argo-cd.readthedocs.io/en/stable/user-guide/sync-waves/)에서 `PreSync` Job이 같은 digest로 `/app`에서 `java -cp 'BOOT-INF/classes:BOOT-INF/lib/*' com.moduta.common.persistence.MigrationApplication`을 실행한다. `SPRING_FLYWAY_URL`은 직접 RDS 주소다. 선택 동기화는 hook을 건너뛸 수 있어 금지한다. 마이그레이션 성공 전 새 버전 기동을 허용하지 않는다.
- 최대 300초, 자동 재시도 0회다. 성공 Job은 `HookSucceeded` 정책으로 정리되므로 외부 수집기가 UID·revision·digest·로그·적용 이력과 체크섬을 먼저 보존해야 한다. 실패와 시간 초과 시 기존 버전을 유지하고 원인과 실제 DB 상태를 확인한다. 증빙 보존, 이전 Job의 종료·승인된 정리와 중복 부재 확인 후 같은 이름으로 전체 동기화를 다시 검토한다. 무조건 삭제·강제 재기동·자동 DB 역변환은 하지 않는다.
- DB Pod 50개 × 풀 상한 5개로 기본 250개다. 동시에 바뀌는 단위마다 종료 중 Pod와 surge, Job 연결을 더하고 관리 연결도 남긴다. 모의값은 `250 + (2 + 1) × 5 × N + 2 × N + 10`으로 한 단위 277개, 두 단위 294개다. 실측값이 없거나 300개 또는 승인 동시 수를 초과하면 중단한다. 최초 등록도 전체 일괄 동기화를 피한다.

## 판정과 복구

`judge`의 정상 판정에는 승인된 인프라 SHA, 전체 동기화 종료, `Synced`와 `Healthy`, 필요한 Job의 성공, 이번 시도의 검증된 ReplicaSet 소속 두 Pod의 실제 digest·배치·Ready·응답이 필요하다. [기동 단계](#최초-기동과-전체-운영)에 맞춰 운영 중인 서비스의 응답을 확인하고 Gateway는 서로 다른 Pod UID 두 개를 대조한다. 운영 수집자는 실제 컨테이너 이미지 ID를 승인 매니페스트 digest로 대조한 뒤 기록한다. 관측 누락·진행 중·불명확한 실패는 수동 확인으로 넘긴다.

`STARTING`과 `FULL` 모두 배포·복구로 교체한 서비스의 응답 `podUid`를 해당 단위의 현재 검증 대상 ReplicaSet 소속 Pod UID와 대조한다. `web`은 `central/admin-web`, `seoul`은 `seoul/rental-regional`, `daejeon`은 `daejeon/rental-regional`에 대응한다. 구버전·타 서비스·출처 불명의 응답은 보류한다. 변경하지 않은 운영 서비스의 필수 응답은 유지하되 새 ReplicaSet을 요구하지 않는다. `FULL`에서 별도 응답 키가 없는 서비스의 롤아웃 검사도 유지한다.

- 종료 코드 0은 요청한 단계의 성공이다. 2는 입력, 승인 또는 안전 조건 미충족이다. 3은 검증된 실패에 대한 복구 후보를 준비했다는 뜻이다. `--out`을 지정할 때만 새 디렉터리에 결과를 쓴다.
- `judge` 또는 `recover`는 같은 키의 최근 실패와 앞선 마지막 검증 성공을 연결한다. 정상 버전의 현재 가용성·승인, 현재 DB 스키마와의 호환성이 확인돼야 한다. DB 복구에는 구버전 Job을 렌더링에서 제외한다. 이미 실행한 SQL을 되감지 않는다. 최초 배포 실패, 호환 불가, 승인 철회, 이력 불명, 복구 실패는 담당자가 개입한다.
- [복구 절차](../README.md#장애가-발생하면)에 따라 같은 검토·병합 과정을 거쳐 이전 정상값을 새 커밋으로 반영한다. `verify`로 새 revision과 실패·정상 이력의 연결, 전체 건강 상태를 다시 본다. 재귀 복구, 단독 `kubectl rollout undo`, 과거 커밋 강제 이동은 금지한다.
- [중단과 철거](../docs/deployment-decision.md#5-요청-순서가-바뀌어도-이전-배포를-막는-기준)는 영속 기록으로 관리한다. 현재 `tenantId/jobId`와 revision, 중단 대상, 철거 이력, 실행 중 작업을 시작 시점과 출력 직전에 대조한다. 중단 대상은 해당 작업이다. 다만 중단 기록이 현재 작업에 걸려 있는 동안 양쪽 지역 증빙에 의존하는 배포와 복구도 보류한다. 철거는 해당 지역의 새 작업까지 막는다. 파일 잠금은 로컬 출력만 보호한다. 실제 Git 쓰기와 병합까지 같은 지자체의 배포·중단·철거를 직렬화하고 늦은 PR과 재시도, 기존 자동 동기화의 재생성을 막는 별도 통제가 필요하다. 차단·진행 작업 정리·보존 검증 전에는 철거 완료를 회신하지 않는다. 이벤트 발행과 자원 삭제는 수행하지 않는다.
- [시험일 종료와 복원](../README.md#시험일별-종료와-복원) 시 배포 요청과 동기화를 먼저 멈춘다. 기존 복제본·확장·버전과 미처리 이벤트를 기록하고 다음 날 실제 상태와 증빙을 재확인한 뒤 단계별로 재개한다.

### 관측과 승인 갱신 및 실패 종결

- 이미지·경로·공통 설정의 미해결 실패가 하나라도 남으면 무관한 웹을 포함해 새 일반 배포를 보류한다. `history`에는 원래 배포 ID·적용 SHA·시도, 실제 설정 해시 `runtime`, 적용 트리 `tree`, 작업·스키마 조건 `constraints`, `lease`, 두 변경 해시를 보존한다. 관측은 해당 시도의 `observations`와 대조한다. 승인만 바뀌어도 과거 관측을 새 SHA로 옮기지 않는다.
- `develop`에 문서가 앞서 있으면 적용 기록으로 `judge`·`verify`를 수행한다. 일반 배포의 확정 실패는 `failed`, `recovery=not prepared`와 코드 2로 남고 복구 파일은 쓰지 않는다. 문서 작업을 별도로 보존하고 정상 검토로 브랜치 정합성을 회복한 뒤 같은 실패 관측으로 다시 검사한다. 미확정 결과는 수동 확인한다.
- 재승인 시 원래 적용 커밋과 최신 `main` 전체를 비교해 승인표만 달라졌는지 확인한다. 신뢰하는 발급자가 `renewal`에 `pin=failure_pin(현재증빙, 실패기록)`, `approvalOnly=true`, `authorized=true`, 발급·만료 시각을 제공한다. 원래 관측, 최신 SHA·트리·잠금, 실행 이미지와 설정, DB 스키마·호환성, 대상별 구독, 두 지역 작업 번호·중단·철거, 발행·승인 유효성을 모두 재검사한다. 증빙이 만료되거나 달라지면 자동 진행하지 않는다.
- 복구 패치 생성이나 배포만으로는 실패를 해제하지 않는다. 별도 `verify` 성공 또는 최초 기동 수동 재시도의 `judge` 성공 뒤 외부 검증자가 [종결 해시](../scripts/gitops/ledger.py) `resolution`으로 실패·성공 식별자와 양쪽 관측, 대상·값을 묶어 `resolutions[실패 관측 키]`에 보관한다. 모의 시험의 `confirm`은 운영 증빙을 발급하지 않는다. 복구가 실패하면 수동 대응으로 넘긴다.

### 신규 Pod가 없는 PreSync 실패

DB 서비스의 Flyway 실행이 필요한 배포에서만 아래 조건을 모두 대조한다. 두 기동 단계에 같은 기준을 적용한다.

1. 대상과 인프라 revision이 일치하고 전체 동기화의 관측이 종료됐다(`mode=full`, `query=complete`, `terminal=true`).
2. `migration`의 대상·네임스페이스·Job 이름·Git SHA·승인 digest·고유 `jobUid`가 보관한 원본과 일치한다. `archived=true`, `beforeRollout=true`, Job 자체의 `terminal=true`와 종료 사유를 확인한다. `failed`와 Job 기한 초과 `timeout`을 구분한다. 조회 시간 초과, 진행 중, 같은 UID의 중복 사용은 보류한다.
3. 수집자가 해당 시도의 Sync 미진입을 확인해 `phase=PreSync`로 기록한다. 이 시도의 관측은 `rollout=not-started`, `replicaSet=null`, `pods=[]`를 **모두 명시**한다. 키 누락, 신규 RS·Pod·Ready 또는 성공 증빙과의 충돌은 종료 코드 2다. 이때 복구 ID·패치·출력 디렉터리를 만들지 않는다.
4. 기존 버전의 `Healthy`나 구 Pod 응답은 별도로 취급한다. 중단이 확인된 단위의 신규 응답만 Job 증빙으로 대체한다. 다른 지역의 Rental, 웹, Gateway 두 대 등 해당 단계에서 필요한 응답은 계속 검사한다.

재배포라면 현재 실패 기록과 직전 정상 버전, 유효한 승인과 가용성, 스키마 호환성 및 작업 잠금까지 확인한 뒤 코드 3으로 복구 후보를 제공한다. 첫 기동 실패, 증빙 충돌이나 안전 조건 미충족은 코드 2로 보류한다. 복구에서는 Flyway를 다시 실행하거나 DB를 역변환하지 않는다. 별도 `verify`가 성공해야 복구를 완료로 판정한다. 복구 실패 시 재귀 복구를 금지한다.

### 같은 버전을 다시 배포할 때

서울 Rental v1 → v2 실패 → v1 복구 → v2 재배포 시 새 RS(`Rollout`)와 이전 RS 재활성화(`Reactivated`)를 구분한다. 이전 실패 RS도 최초 생성 시각·적용 SHA·관측, 대상과 네임스페이스, Deployment 이름·소유자 UID, Pod 템플릿과 이미지 digest를 다시 대조한다. 직전 Deployment보다 증가한 세대와 rollout revision, 현재 세대 관측, 이번 Pod의 UID·RS 소속·Ready·실제 응답을 확인한다. 과거 응답이나 UID만으로 통과하지 않는다. 재실패하면 새 시도의 실패로 복구하고 아래 잔여 Pod와 트래픽 검사까지 반복한다. 경로 재전환도 같은 기준을 적용한다.

### 기존 ReplicaSet을 유지한 복구

서울 Rental v1의 두 Pod가 계속 응답하는 상태에서 v2 Flyway가 성공해도 첫 v2 Pod가 Ready에 이르지 못할 수 있다. v1으로 복구하면 Kubernetes는 같은 Pod 템플릿의 기존 RS를 다시 선택하고 rollout revision을 올릴 수 있다. 복구 커밋마다 새 RS가 생긴다는 가정은 성립하지 않는다. 다음 기준을 `STARTING`과 `FULL`에서 단위별로 적용한다.

| 복구 방식 | 직전 시도와 현재 판정 |
| --- | --- |
| `Retained` | 해당 DB 단위의 PreSync가 실패·시간 초과로 끝나 Sync가 시작되지 않았다. 동일한 정상 RS와 숫자형 rollout revision을 유지하며 세대가 뒤로 가지 않는다. |
| `Reused` | 실제 롤아웃 이후 직전 정상 RS를 다시 사용한다. 실패 시도보다 Deployment 세대와 rollout revision이 모두 진전해야 한다. |
| `Rollout` | 새 RS의 생성 Git SHA가 복구 SHA이고 UID는 해당 단위의 기존 이력에 없다. 세대와 rollout revision도 진전해야 한다. 구독 등으로 정상 버전과 목표 템플릿이 달라지면 이 방식만 허용한다. |

1. **외부 수집자가 매 시도마다 확인한다.** Argo CD 전체 동기화 결과, 보관한 Job, Deployment → RS → Pod의 소유 관계를 읽고 `controllers`에 `key, revision, evidence, observedAt, phase, job, replicaSet, status, podUids, subscription`을 보관한다. `observedAt`은 해당 관측의 `issued`와 같은 Unix 초다. Job이 없으면 null이다. PreSync 중단은 새 RS와 상태가 null이고 새 Pod가 없어야 한다. 이력 누락·역순·중복 Job은 보류한다.
2. **현재 소유 관계와 최초 생성 기록을 구분한다.** 관측의 `infra`와 단위 `revision`은 복구 Git SHA다. RS의 `revision`은 최초 생성 Git SHA다. RS의 UID·생성 시각·대상·네임스페이스·Deployment 이름과 소유 UID, 승인 digest와 템플릿을 대조한다. 소유 UID는 관측의 `deploymentUid`와 일치해야 한다. 클러스터가 붙인 기본값과 해시 라벨을 구분해 실제 템플릿을 Kustomize의 Deployment `.spec.template`과 대조하고 정규화한 해시를 기록한다. 재사용은 같은 서비스의 최초 생성 이력과 직전 검증 성공 기록이 모두 일치할 때만 허용한다.
3. **DB 호환성을 지역별로 확인한다.** 복구 후 최종 이미지를 먼저 정한다. `prepared[단위 ID].compatibleWith`는 해당 `image:<단위 ID>` 승인 값의 해시여야 한다. 종료 유예 시간 90초나 공통 설정 전체의 해시는 사용할 수 없다. 서울·대전의 이미지가 같아도 지역별 계정과 스키마를 각각 확인하고 비어 있지 않은 `currentSchema`와 `checkedSchema`를 대조한다. 한쪽은 PreSync에서 중단되고 다른 쪽은 롤아웃을 마칠 수 있다. 각 단위의 복구 방식을 따로 판정한다. 실패 관측, 직전 정상·실패 기록, 복구 이미지와 스키마·구독, 지자체 작업 번호를 `failureEvidence`에 묶어 재검사한다. 미해결 DB 실패를 일반 변경으로 우회하지 않는다.
4. **복구 시점에 다시 관측한다.** 관측 `deployment`와 독립 기록 `status`에서 `generation`과 `observedGeneration`이 같아야 한다. `rolloutRevision`은 양의 정수다. 롤아웃을 시도했다면 복구 SHA에서 `failedReplicaSet`을 다시 조회한다. 실패 RS의 UID와 소유자, 조회 완료, 목표·실제·Ready 수 모두 0, 잔여 Pod와 트래픽을 받는 대상 모두 없음을 확인한다. 실패 Pod UID는 현재 응답 집합과 겹칠 수 없다. 조회 실패나 일부 조회는 보류한다.
5. **실제 응답을 확인한다.** 전체 동기화 종료, `Synced`·`Healthy`, 현재 RS 소속의 서로 다른 두 Pod와 배치·Ready·실행 digest·개별 응답을 대조한다. 기존 RS를 쓸 때는 `FULL`에서도 Bike나 결제처럼 별도 응답 키가 없던 대상에 단위 ID로 응답을 추가한다. Pod가 교체돼도 현재 소유권과 응답을 새로 확인해야 한다. 웹과 Gateway 이미지·경로 원복에도 같은 원칙을 적용한다. Gateway는 ConfigMap 참조와 두 Pod의 이력 조회도 대조한다.

별도 `verify`가 코드 0으로 끝나야 복구 완료다. 강제 재시작용 값 추가, Pod 삭제, Flyway `repair`·`clean`을 수행하지 않는다. 다음 정상 이미지 배포는 다시 PreSync Job과 신규 RS를 확인한다. [Flyway 시험](../scripts/gitops/test_flyway.py)과 [복구 시험](../scripts/gitops/test_recovery.py)은 새 RS라고 신고하면서 과거 UID만 끼워 넣는 경우와 독립 증빙을 갖춘 재사용을 분리한다. 실제 수집기·클러스터 동작은 운영 승인 후 확인한다.

### 철거 완료 후 배포와 복구

직접 변경하는 지자체는 `ACTIVE`이고 철거 기록이 없어야 한다. 지역 이미지·overlay, 양쪽에 영향을 주는 공통 base, 해당 번호의 경로 변경에 같은 규칙을 적용한다. 과거 승인이나 복구로 지역을 되살릴 수 없다. 중단, 진행 중인 철거, 구 작업 번호, 현재 revision 불일치나 모순된 기록은 보류한다.

영향 확인만 필요한 지역은 독립 기록이 `RETIRED`이고 `teardowns`의 마지막 철거 작업이 현재 `jobId`와 같으며 진행 작업이 없을 때만 완료로 인정한다. 기록은 삭제하지 않는다. 서울 철거 후 중앙 웹·결제와 대전 Bike는 서울 Pod 없이 배포·복구할 수 있다. Gateway 이미지 교체·복구와 다른 지역의 경로 변경에는 철거 번호의 중앙 경로 승인과 두 Gateway의 지역 410·전달 0건 및 유형별 중앙 처리 증빙이 필수다. 이 경우 첫 Pod 정체만으로 복구 후보를 만들지 않는다.

#### 철거 완료 상태 재검증

`REMOVED` 적용 후 두 Gateway가 응답해도 Argo CD의 최종 상태가 `Degraded`라면 `judge`는 종료 코드 2와 `recovery=revalidate-removed`를 반환한다. 철거 번호를 그대로 두고 후속 배포를 보류한다. 역방향 패치, 지역 서비스 재생성, 동일 상태 재배포 또는 최초 기동용 `retry`로 해소할 수 없다.

1. 원인을 해소한 뒤 독립 검증자가 기존 실패의 적용 SHA·시도·관측 해시, 대상 번호와 철거 작업, 승인한 설정과 해시, 기존 Controller 이력을 [`removal_pin`](../scripts/gitops/release.py)과 대조한다. 실패 관측 이후에 발급한 유효한 `authorization`에 해당 `pin`, `reviewed=true` 및 발급·만료 시각을 포함한다.
2. 승인 후 같은 Deployment와 ReplicaSet의 최신 두 Pod를 각각 확인한다. Pod와 응답마다 `sample=[승인 해시, 관측 발급 시각]`을 기록한다. 두 UID의 이미지·설정·Ready·응답, 전체 동기화의 `Synced`·`Healthy`, 철거 번호의 지역 410과 전달 0건(서울 예시 `regionalForwards={"001":0}`), 별도 중앙 조회 및 다른 지자체 처리 결과를 확인한다. 새로 교체된 Pod가 있으면 최신 목록으로 재검증한다.
3. 발급자가 원래 Controller 기록 `appliedController`, 승인 `authorization`, 새 관측 `report`를 `removalChecks[실패 관측 키]`에 보관한다. 검토자는 저장소 밖의 같은 보고서로 `python3 scripts/gitops/cli.py revalidate-removed --input "$REPORT"`를 실행한다. 이 명령은 Git·클러스터·증빙 저장소를 변경하지 않는다.
4. 성공 시 외부 발급자가 쓰기 잠금 아래 승인과 관측의 유효성을 다시 확인하고, 반환된 `resolution`을 `resolutions[실패 관측 키]`에 최신 Controller 목록과 함께 원자적으로 기록한다. 원 실패와 관측 해시 및 재검증 기록은 유지한다. 발급 전 재시작하면 입력을 다시 확인하며, 해소 후 같은 요청은 거절한다. 다른 미해결 실패가 있으면 후속 배포는 계속 보류한다.

[로컬 연속 시험](../scripts/gitops/test_gateway_recovery.py)은 발급 주체와 관측을 모의한다. 외부 발급자의 보관·동시성 제어와 실환경 응답은 별도 확인이 필요하다.

#### 중앙 소비자 구독 승인

- 중앙 소비자 7종은 각각 보호된 승인표와 외부 승인 기록의 `approved["image:central/<서비스>"].subscription`을 사용한다. `target`은 단위 ID, `tenants`는 중복 없이 정렬한 3자리 문자열 목록이며 `issued`·`expires`를 확인한다. 두 승인과 실제 목록이 일치해야 한다. 외부 수명 주기 기록과 대조해 현재 활성 번호만 모두 허용한다. 누락·만료·타 서비스용 승인·빈 목록이면 해당 변경을 보류한다.
- 이력 조회를 중앙으로 전환해도 철거 전에는 구독을 유지한다. 서울 철거 후에는 `["002"]`, 대전 철거 후에는 `["001"]`만 허용한다. 과거 경로와 철거 이력은 보존한다. 이전 이미지로 돌아가도 **현재 승인한 번호**를 사용한다. 이전 템플릿과 다르면 기존 RS를 사용할 수 없다.
- 한 서비스의 승인된 이미지 변경과 함께 [출시 기록](releases.json)의 해당 `tenants`와 그 서비스의 `MODUTA_TENANTS`만 바꾼다. 정방향과 복구 패치를 모두 검토한다. 구독만 바꾸거나 다른 서비스까지 일괄 갱신하는 패치는 지원하지 않는다. 철거 작업자는 해당 소비자의 기존 구독 중지와 서비스별 갱신을 별도로 완료해야 한다. 이 검사가 실행 중인 Pod를 정리하지는 않는다. [양방향 철거 시험](../scripts/gitops/test_subscriptions.py)에서 변경 범위와 원복을 확인한다.

### Gateway 경로 ConfigMap 보존

`gateway-routes` 개별 생성기의 `options.annotations`만 `argocd.argoproj.io/compare-options=IgnoreExtraneous`를 지정한다. 최초 출력을 포함해 `gateway-routes-<hash>`마다 적용한다. [Argo CD의 생성 리소스 비교 규칙](https://argo-cd.readthedocs.io/en/stable/user-guide/compare-options/)에 따라 이전 해시의 잔존 객체가 전체 동기화 판정에 주는 영향만 제외한다. 현재 설정의 내용·해시 참조와 실제 `Synced`·`Healthy` 검사를 유지한다. 다른 생성기·Secret·Deployment·Service에는 예외가 없다.

1. 기동 승인 후 대상 클러스터·네임스페이스·Application과 소유권부터 확인한다. 현재 목표와 이전 ConfigMap의 이름, 비교 옵션, 내용 해시 및 연결된 실행 이력을 읽기 전용으로 대조한다. 구·신규 ReplicaSet과 실행 중이거나 종료 중인 Pod의 참조도 기록한다.
2. 기존에 생성된 이전 객체에는 옵션이 소급되지 않는다. 옵션 없는 이전 객체가 남았으면 동기화 성공이나 철거 완료를 선언하지 않는다. 다른 앱과 공유하지 않는지, 보존·감사·복구 요건을 충족하는지 확인하고 담당자 승인 후 해당 객체의 메타데이터 보완 여부만 별도로 검토한다. 일괄 예외나 자동 삭제를 사용하지 않는다.
3. A → B → A에서 매번 현재 서비스 중인 두 Pod의 ConfigMap 참조와 실제 조회를 확인한다. B는 다른 이름이어야 하고 같은 A는 원래 이름을 참조해야 한다. 차이가 남거나 상태가 저하되면 보류한다. 로컬 시험은 Kustomize 실제 출력과 잔존 객체의 모의 비교까지 수행한다. Argo CD의 실제 비교·상태와 Pod 교체는 승인 후 별도로 실측한다.

### 첫 신규 Pod가 멈춘 경우

관측 단위마다 `query=complete`로 조회 완료를 입증한다. 조회 타임아웃과 롤아웃 기한 초과를 구분한다. 현재 revision·대상·전체 동기화, 새 ReplicaSet UID, Pod UID·소유자·노드와 이미지, 실제 Pod 수 및 Ready 합계가 일치해야 한다. 조회 실패, 진행 중, 이전 소유자 혼입, 중복·누락·모순은 종료 코드 2다.

기존 두 Pod가 정상이어도 `maxUnavailable=0`, `maxSurge=1`에서는 첫 신규 Pod가 계속 NotReady면 두 번째가 생기지 않을 수 있다. `terminal=true`, `rollout=timeout`, `health=Degraded`, `desired=1`, `ready=0`이고 대상 digest와 워커가 맞는 신규 Pod 하나가 응답하지 않으면 확정 실패로 처리한다. Gateway는 이때만 두 신규 응답 대신 `smoke.gatewayUnavailable`에 `reason=first-pod-not-ready`와 같은 `infra`, `replicaSetUid`, `podUid`를 기록한다. 철거 완료 번호가 있거나 중앙 전환 상태에서 Gateway 이미지를 교체할 때는 두 대의 이력 증빙이 필요하므로 이 사유만으로 복구 후보를 만들지 않는다. 해당 기동 단계의 나머지 관측은 유지한다. 단순 누락이나 이전 Gateway의 정상 응답으로 대체할 수 없다. 웹·서울 Rental은 해당 신규 Pod UID의 응답 시도에 `responding=false`와 `ok=false`를 함께 기록한다. 이전 Pod만 성공하거나 응답 증빙이 없거나 서로 모순되면 확정 실패로 판정하지 않는다.

종료 코드 3은 유효한 증빙·실패 이력과 마지막 정상 버전·승인·스키마 호환성·중단 및 철거 검사까지 통과한 복구 후보에만 적용한다. 신규 롤아웃의 성공에는 새 Pod 두 개의 Ready와 응답이 필요하다. [기존 RS를 유지한 복구](#기존-replicaset을-유지한-복구)에서도 현재 소속 Pod 두 개를 확인한다. 복구 중 같은 장애가 나면 추가 자동 복구를 중단한다.

### 두 번째 Gateway Pod가 멈춘 경우

첫 교체만 성공하고 두 번째 Pod가 준비되지 않으면 `second-pod-not-ready`와 함께 정상 버전 한 대와 실패 버전 한 대의 실제 트래픽 목록을 보존한다. 승인된 복구에서 직전 정상 RS를 다시 사용하는 `Reused`라면 계속 응답하는 정상 Pod 한 대만 유지할 수 있다.

- `replacement.steps`에는 실제로 교체한 한 대의 전후 목록을 기록한다. `remaining`에는 복구 목표 RS에 속하고 승인된 설정을 계속 사용한 UID 하나만 남아야 한다. 실패 RS의 Pod·트래픽은 모두 0이어야 한다.
- 유지한 Pod와 새 Pod의 UID, Deployment 소유 관계, 이미지 digest, 설정 해시, Ready와 개별 응답을 대조한다. 양쪽 Pod와 응답에 이번 복구의 `sample=[deploymentId, attempt, issued]`가 필요하다. 이전 검증 결과, 한 대의 중복 응답, 다른 RS 또는 혼합 설정이면 `verify`가 거절한다.

### 두 Gateway의 이력 조회 확인

Gateway 최초 기동·복구, 경로 변경·원복, 중앙으로 전환한 번호가 있는 Gateway 이미지 교체에는 두 대의 이력 조회 증빙이 필요하다. 철거 후에는 다른 서비스의 배포·복구에서도 운영 중인 두 Gateway를 확인한다.

[철거 전 조회 전환과 검증](../docs/deployment-decision.md#철거-전-조회-전환과-검증) 및 [원복 순서](../docs/deployment-decision.md#검증-실패와-조회-전환-원복)를 따른다. `route:001`과 `route:002`는 승인된 키의 문자열 번호와 승인된 `moduta.gateway.regions` 상태를 비교한다. `history`는 관측 자료 또는 출시 이력에만 사용한다. 각 Gateway별로 `smoke.gateway-1.history`, `smoke.gateway-2.history`에 아래의 독립 요청들을 기록한다.

| 요청 | 중앙 전환 | 지역 원복 |
| --- | --- | --- |
| 각 번호 RT-GWY-06 | 410, 지역 서비스에 전달하지 않음 | 일반 200, 0건·전체 탈퇴 입증 시 실제 지역 처리와 404 `RNT_RIDE_NOT_FOUND` |
| 각 번호 RT-GWY-14 | 별도 요청으로 중앙 Rental이 처리한 유형별 200·404·409 확인 | 중앙 전달 경로를 유지하고 지역 복구는 별도 검증 |

두 번호가 모두 `WITH_HISTORY`인 GitOps 전환 시험에서는 서울(`001`)·대전(`002`) 각각 지역 410과 별도 중앙 200을 확인한다. 대전만 원복하면 대전 지역 200과 서울 지역 410·중앙 200이 필요하다. 철거 증빙은 다른 활성 지역의 실제 처리 200도 필요하므로 두 지역이 모두 차단된 구성에서는 발급할 수 없다. [독립 검증](../docs/tenant-checks.md)에서 404·409를 승인하려면 유형과 정확한 코드, 실제 처리 기록을 대조한다.

응답 본문과 원본 인증정보는 남기지 않는다. 전체 탈퇴 원복에서는 요청 번호와 타 지역 처리·혼입 여부를 대조한다. 요청별 `infra`, `podUid`, `tenantId`, `route`, `status`, `servedBy`를 수집한다. `servedBy`는 실제 처리한 서버의 주소로 확인하며 미전달 시 명시적으로 null을 기록한다. 자동 재전송·리다이렉트와 다른 서비스의 응답은 성공으로 인정하지 않는다. 일반 `ok`와 403, `/api` 제거 횟수, 내부 단말, 웹·지역 응답 검사도 적용한다.

한 대만 전환되거나 원복되면 철거를 보류한다. 완전한 관측과 독립적인 실패 기록이 모두 있어야 복구 후보를 검토할 수 있다. 한쪽 증빙이 없거나 상충하면 자동 복구도 보류하고 원본과 서비스를 유지한다. 두 대 모두 지역 상세 조회를 회복하기 전에는 중앙 전환 기록을 무효화하지 않는다.

## 복구 모의 시험

로컬 검사 환경에서 아래를 실행한다. `--lab`은 임시 디렉터리의 명시적 모의 입력만 받는다. 현재 작업 트리와 Git 인덱스는 바꾸지 않는다.

```sh
set -eu
tmp="$(mktemp -d)"
ops() { python3 -B scripts/gitops/cli.py "$@"; }
ops example --key image:seoul/rental-regional --out "$tmp/a"
ops register --lab "$tmp/a" --unit seoul/rental-regional --enable --out "$tmp/preview"
ops prepare --lab "$tmp/a" --input "$tmp/a/request.json" --out "$tmp/deploy"
ops recheck --lab "$tmp/a" --input "$tmp/deploy"
ops simulate --lab "$tmp/a" --input "$tmp/deploy" --failure --out "$tmp/b"
code=0
ops judge --lab "$tmp/b" --input "$tmp/b/observation.json" --out "$tmp/back" || code=$?
test "$code" = 3
ops recheck --lab "$tmp/b" --input "$tmp/back"
ops simulate --lab "$tmp/b" --input "$tmp/back" --out "$tmp/c"
ops verify --lab "$tmp/c" --input "$tmp/c/observation.json"
```

최초 기동 연습은 새 임시 경로에서 `example --initial --key image:seoul/rental-regional`로 시작한다. 위 `register --enable` 예시는 건너뛰고 `prepare → recheck → simulate → judge`를 실행한다. `simulate`에서 `--failure`를 빼면 서울 응답만으로 `verified`가 되고, 실패를 주입하면 코드 2와 복구 디렉터리 부재를 확인한다.

같은 절차를 매번 새 임시 경로에서 반복한다. 첫 신규 Pod 정지는 첫 번째 `simulate`에서 `--failure` 대신 `--stall`을 사용한다. `example --key route:001` 또는 `route:002`로 시작하면 `--failure`는 두 번째 Gateway만 전환에 실패한 경우를, `--stall`은 새 Gateway 한 대가 멈춘 경우를 재현한다. 복구 `simulate`에는 두 옵션을 모두 생략한다. 정상 전환 시험은 첫 번째 `simulate`부터 옵션을 생략하고 `judge`의 종료 코드 0과 복구 디렉터리 부재를 확인한 뒤 종료한다.

`base:rental-regional`은 양쪽 지역의 종료 유예 시간, `route:001`은 서울 이력 조회 경로, `image:ai/average`와 `image:ai/models`는 각각 AI 이미지, `model:seoul`은 서울 모델만 바꾸는 연습이다. 모의 출력과 패치는 검토용이며 실제 배포 PR에 사용하지 않는다.
