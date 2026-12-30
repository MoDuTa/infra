# Prometheus와 Grafana 운영 절차

[기본 구성](../kubernetes/metrics/runtime/)은 수집기 자체를 관찰할 수 있는 배포 검토본이다. [Zipkin](monitoring-zipkin.md)은 개별 호출과 비동기 전파를, Prometheus는 시간에 따른 집계와 대상 상태를, Grafana는 대시보드와 비교를 담당한다. 배포와 실제 업무 수집은 승인 전까지 보류한다.

```mermaid
flowchart LR
    U["승인된 운영자"] -->|loopback| G["Grafana 3000"]
    G -->|PromQL 9090| P["Prometheus"]
    P -->|자체 수집| P
    P -->|metrics 3000| G
    P -. 승인 후 Pod 탐색 .-> A["Kubernetes API 443"]
    P -. 승인 후 .-> B["중앙 12 · 서울 7 · 대전 7"]
    P -. 승인 후 .-> S["kube-state-metrics 8080"]
    S -. 상태 조회 .-> A
    P -. 승인 후 .-> K["Kubelet 10250"]
    B -. 별도 추적 승인 .-> Z["Zipkin 9411"]
```

## 수집 계약

| 대상 | 경로와 접근 | 상태와 근거 |
| --- | --- | --- |
| Prometheus 3.17.0 | localhost:9090/metrics | 기본. 자체 수집 시간, head 시계열·블록 바이트, 프로세스 RSS |
| Grafana 13.4.1 | grafana:3000/metrics | 기본. up, 프로세스 시작 시각·RSS. 데이터소스는 내부 http://prometheus:9090 |
| 업무 백엔드 | 각 Ready Pod의 8080/actuator/prometheus | 선택안. 서비스별 응답, 접근, 지표 이름과 라벨 승인 필요 |
| kube-state-metrics 2.21.0 | kube-state-metrics:8080/metrics | 선택안. 노드 Ready·할당 가능량, Pod 상태·재시작·요청/한도, Deployment 희망·현재·가용 복제본 |
| Kubelet | 전용 IPv4:10250/metrics/resource | 선택안. 노드·컨테이너 CPU 누적 초와 메모리 working set |
| Zipkin 3.6.1 | zipkin:9411/prometheus | 로컬 공식 이미지에서 /actuator/prometheus와 함께 확인. collector의 messages·spans·dropped·bytes가 있다. 검토 함수만 제공하며 #49 정책 유지 |
| 관리자 웹·AI·ALB Controller·Vault 등 | 미등록 | 권한·실제 계측·보호 경계가 확인될 때 대상별 검토 |

[백엔드 develop 검토 기준](https://github.com/MoDuTa/backend/tree/6b58a716981ad5c4d11b65b5998f54de5cf846a6)의 moduta.service는 Spring Boot Actuator와 Micrometer Prometheus Registry를 포함한다. DeploymentEnvironmentPostProcessor가 배포 설정을 읽으면 spring.application.name과 health,prometheus 노출을 기본 설정한다. 서비스 기본 포트는 8080이며 로컬 재정의가 가능하다. 공통 TrustedRequestFilter는 해당 수집 경로를 예외 처리한다. 별도 관리 포트, Gateway 자체 인증 체인, 각 이미지의 실제 적용, histogram 활성화는 확인이 필요하다. 백엔드 환경변수나 토큰을 임의 주입하지 않는다.

- central은 gateway, account, tenant, policy, notification, billing, payment, settlement, mileage, statistics, simulator, rental이다. region-001(서울)·region-002(대전)는 각각 rental, station, bike, integration, field-ops, report, prediction이다.
- [선택 수집 설정](../scripts/monitoring/metrics/scrapes.py)은 업무 카탈로그에서 허용 쌍을 만든다. Pod SD로 Running·Ready·일반 컨테이너·이름·http TCP 8080을 함께 확인한다. 각 Pod IP 한 개만 수집한다. Pod 재시작·교체·수집 누락은 실제 Ready 명단 및 목표 수와 대조한다. 세 rental은 namespace와 region(central·001·002)으로 분리한다. 실제 배포의 environment는 demo, 격리 시험은 lab이다. 지자체 식별은 현재 승인된 이름으로 제한한다. #49의 지역 라벨 논의를 이 접근 범위에 자동 적용하지 않는다.
- job·namespace·service·region·pod 외에 허용된 측정 차원만 저장한다. URI는 정규화한 경로 중 명시한 후보만 통과시킨다. 쿼리 문자열, 개인·업무 식별자, 세션, 헤더, traceId, 예외 원문 등을 보내지 않는다. 송신 전 정제가 선행 조건이다. 미등록 경로·예외 차원은 제외돼 전체 요청량이나 5xx가 과소 집계될 수 있다. 삭제한 차원으로 시계열이 충돌하거나 요청 로그와 차이가 나면 중단하고 백엔드에서 차원을 정규화한 뒤 승인표를 갱신한다. API 전체 건수로 간주하지 않는다.
- Kubelet 경로는 파일시스템 전체를 제공하지 않는다. TSDB 블록 외 WAL·emptyDir·노드 디스크는 시험 전후 플랫폼 운영자가 사용량과 DiskPressure를 별도 대조한다. Node Exporter의 호스트 마운트, cAdvisor의 추가 차원과 권한, Operator 스택의 CRD와 관리 비용을 피했다. Node Exporter는 배치하지 않으며 수요 비교만 계산한다.

### JVM GC 일시 정지 표본

[백엔드 버전 목록](https://github.com/MoDuTa/backend/blob/3beae2245c0dddcadc2e2c52b685a10b270fb461/gradle/libs.versions.toml)의 Spring Boot 4.2.1 BOM은 Micrometer 1.18.1을 지정한다. JDK 21의 수집 알림에서 [JvmGcMetrics](https://docs.micrometer.io/micrometer/reference/reference/jvm.html)가 읽는 수집기 이름(gc), 동작(action), 원인(cause)을 jvm_gc_pause_seconds_count와 jvm_gc_pause_seconds_sum 양쪽에 보존한다. [metric relabeling](https://prometheus.io/docs/prometheus/latest/configuration/configuration/#metric_relabel_configs)에서 라벨을 지워도 값이 합산되지 않는다.

- [GC_LABELS](../scripts/monitoring/metrics/scrapes.py)는 G1·Serial·Parallel의 검토한 수집기 이름, minor·major 동작과 G1 Evacuation Pause, Allocation Failure, System.gc() 등 명시한 원인만 허용한다. 다른 업무 지표에서는 세 라벨을 제거한다. 요청 식별자와 임의 원문은 보관하지 않는다.
- 일부 라벨이 없으면 나머지 식별 차원을 유지한다. 무라벨 단일 표본도 지원한다. 비어 있지 않은 미승인 값은 표본 자체를 제외한다. 송신 시점에 이미 식별자가 같으면 구분할 수 없으므로 원본에서 유일성을 확보한다. 같은 Pod에서 사전 합계와 상세 표본을 함께 내보내면 이중 집계되므로 수집 승인을 보류한다.
- 활성화 전과 JVM·수집기 변경 후 한 Pod에서 같은 시점의 노출 원본과 저장 결과를 비교한다. 두 지표에 각각 `count by (namespace, service, region, pod, instance, gc, action, cause) (jvm_gc_pause_seconds_count)`와 동일한 sum 지표 조회를 실행한다. 각 키의 개수 1, 두 키 집합의 일치, 연속 표본 수와 증가량을 확인한다. up=1이거나 중복 경고가 없어도 누락될 수 있다. 미지원 값이나 누락이 있으면 해당 구간을 불완전으로 기록하고 수집 전후 표본 수, 대상 오류와 중복 로그, 송신기 버전을 확인한다. 비식별화한 제한된 값만 재검토·회귀 시험 후 승인한다.
- GC 패널은 시계열별 [5분 증가량](https://prometheus.io/docs/prometheus/latest/querying/functions/#increase)을 계산한 뒤 namespace·서비스·지역별로 합산한다. 횟수와 초를 구분하고 정상 0은 유지한다. 결측·비유한 합계는 표시하지 않는다. 로컬 시험은 중앙·서울 두 Pod·대전의 4개 합성 대상에서 지표당 7개 시계열을 확인한다. 실제 업무 연동은 승인 후 시험한다.

## 플랫폼 자원

[산정 코드](../scripts/gitops/capacity.py)의 `python3 scripts/gitops/capacity.py` 출력 중 monitoring을 사용한다. 단위는 m / Mi / Pod다. 플랫폼 t3.large 1대에서 시스템 400m·1,536Mi·6슬롯을 빼면 1,600 / 6,656 / 29다. CNI·kube-proxy·스토리지 DaemonSet과 CoreDNS 등의 실제 배치가 유보량을 넘는지 확인한다. 유보량과 시스템 Pod를 이중 차감하지 않는다.

| 상태 | 요청량 | 잔여량 |
| --- | ---: | ---: |
| 두 도구 제외, Zipkin 포함 | 1100 / 2832 / 13 | 500 / 3824 / 16 |
| 기존 계획 = 기본 구현 | 1450 / 4112 / 15 | 150 / 2544 / 14 |
| 상태 수집기 추가 | 1500 / 4240 / 16 | 100 / 2416 / 13 |
| 선택안 + Prometheus 중첩 | 1750 / 5264 / 17 | −150 / 1392 / 12 |
| 선택안 + Grafana 중첩 | 1600 / 4496 / 17 | 0 / 2160 / 12 |
| 선택안 + Zipkin 중첩 | 1600 / 4752 / 17 | 0 / 1904 / 12 |
| 선택안 + Controller 중첩 | 1600 / 4440 / 17 | 0 / 2216 / 12 |
| 선택안 + 새 모니터링 세 Pod 중첩 | 1900 / 5648 / 19 | −300 / 1008 / 10 |

- Prometheus 요청 250m·1Gi, 한도 750m·2Gi. Grafana 100m·256Mi와 500m·512Mi. 상태 수집기 50m·128Mi와 200m·256Mi는 최초 시험 제안이다. 기존 플랫폼 한도 합은 5850m·8808Mi, 선택안은 6050m·9064Mi다. 세 구성 요소만 메모리 한도까지 상승하면 다른 Pod가 요청량이라는 조건에서 1008Mi가 남는다. 실제 메모리·기동 피크가 초과할 수 있다.
- 기존 Controller 2, Argo CD 7, Vault·VSO·Autoscaler·Zipkin 각 1의 계획을 유지한다. Argo CD와 Autoscaler는 추정치다. 추가 사이드카·initContainer·Operator는 없다. 선택 노드 에이전트를 가정하면 대당 50m·64Mi·1슬롯(한도 100m·128Mi), 5대는 250m·320Mi·5슬롯, 10대는 500m·640Mi·10슬롯이 더 필요하다.
- [그룹별 비교표와 Flyway·교체 조건](pod-capacity.md)을 함께 본다. 중앙 한 대는 1100m·3072Mi 부족하다. 중앙 두 대는 각 250m·1792Mi·16슬롯이 남아 한 대에서 Flyway를 실행하면 50m·1408Mi·15슬롯이다. 지역 한 대에서 Flyway 실행 중 CPU 여유는 없다. PreSync와 업무 교체를 분리한다. 최대 10대 중 플랫폼 두 대 선택안은 875/4632/21, 825/4440/21이다.
- 기본 EKS 5대·최대 10대와 별도 Kafka EC2, 72시간 세전 267.78 USD 신청 기준을 유지한다. 부하가 높으면 중복 대상 제거 → 라벨·대상 제한 → 수집·화면 갱신 간격 확대 → 보존량 축소 → 순차 교체 → 선택 수집 보류 순으로 판단한다. CPU 크레딧과 throttling, OOMKilled 및 수집 공백을 측정하기 전에는 전체 수용을 확정하지 않는다.

## 보관과 증빙

30초 간격·8초 제한, 응답 8MB, 대상당 5천 샘플·32라벨·라벨값 128바이트, 기본 job별 최대 12개, 업무 78개다. 52개 업무 Pod와 최대 10개 워커, 자체 2개 및 상태 수집기 1개로 65개를 가정한다. 대상당 500시계열이면 32,500개 × 720회(6시간) = 2,340만 샘플이다. [Prometheus 저장량 추정](https://prometheus.io/docs/prometheus/latest/storage/)에서 샘플당 2바이트를 적용하면 블록은 약 46.8MB, 100대상 × 2천 시계열의 민감도 예시는 약 288MB다. 후자는 부하 가정이며 대상 허용 수를 늘리지 않는다.

보존 목표는 6시간 또는 512MB 중 먼저 도달하는 조건이다. WAL, head, 압축·병합, 인덱스, 라벨 변동으로 전체 파일 사용량이 더 크다. Prometheus emptyDir 2Gi·Grafana 256Mi와 임시 32Mi는 노드 임시 디스크를 사용한다. sizeLimit은 즉각적인 쓰기 제한이나 예약을 보장하지 않는다. 새 PVC·EBS는 없다. 컨테이너 재시작 시 같은 Pod 볼륨은 유지될 수 있으나 Pod 교체·축출·워커 종료 시 소실된다.

시험 직후 및 재기동·워커 종료·정리 전에 담당자가 KST 구간, 시험 번호, 승인 SHA·digest, 적용 비율, 대상 수, 필터, PromQL과 키 지표 집계, 누락 범위를 기록한다. 식별자가 없는 화면과 집계만 Git 밖 0700 폴더에 0600으로 두고 SHA-256을 복사 후 재검증한다. 원문 API, Secret, 쿠키, 개인·업무 키와 쿼리 원문은 제외한다. 저장 실패 시 미확보로 보고하고 유료 사용 시간을 연장하지 않는다.

## 대시보드 판독

[JSON 원본](../kubernetes/metrics/runtime/)은 읽기 전용으로 자동 프로비저닝한다. 시간은 서울 기준, 기본 조회 30분, 갱신 30초다. 환경 → 네임스페이스 → 서비스 → 지자체 → 파드 순으로 좁힌다. 환경만 적용되는 워커·플랫폼 패널은 전역 지표다. 라벨이 없는 지표에 필터를 좁히면 자료가 없을 수 있다.

| UID | 주요 확인 순서 |
| --- | --- |
| moduta-overview | 수집 성공률과 Node·Pod 준비 상태 → 재시작·복제본 → 사용량과 요청 대비 비율. 워커 잔여는 관측한 일반 컨테이너만 뺀 상한이다. 미수집 시스템 Pod·init·오버헤드를 별도 차감한다. |
| moduta-api | 초당 요청·구간 증가량 → HTTP 코드·4xx/5xx → P50·P95·P99. 지표 없는 오류 코드는 미확인이다. |
| moduta-regions | 서비스 rental을 고르고 001·002를 동시에 선택한다. 같은 시간의 부하·지연·오류·Pod·CPU·메모리와 수집 실패를 비교한다. 중앙도 별도로 선택할 수 있다. |
| moduta-runtime | Prometheus·Grafana·Zipkin 수집 상태 → JVM 힙·힙 외·GC·스레드·프로세스 재기동 → 지원하는 DB 풀과 대기 → 수집기 자체 부하와 저장량 |

- [PromQL 생성식](../scripts/monitoring/metrics/boards.py)은 카운터별 rate를 먼저 구해 초기화를 처리하고 집계한다. 구간 increase는 보간된 추정량이다. 오류 비율은 같은 범위의 요청량이 양수일 때만 계산한다. 응답 시간은 초 단위 버킷의 rate를 le와 서비스·지역별로 합쳐 histogram_quantile에 넣는다. 버킷 경계와 +Inf, 각 Pod의 계측 일관성을 확인한다.
- CPU는 초당 CPU 초(코어), working set은 바이트다. 요청량은 메모리 바이트·CPU 코어로 맞춘다. Pod 교체 시 이름별로 확인하고 동일 시계열 프로세스 시작 시각 변화와 재시작 카운터를 구분한다.
- 기본 비활성 대상은 승인 목록을 먼저 확인한다. up=0이면 실패, up=1은 수집 성공만 의미한다. 정상 0건은 원본 시계열에 0이 있어야 한다. 소실된 대상은 up 자체가 사라질 수 있다. 자료 없음이면 대상 명단·필터·시간·표본 수·라벨 탈락·샘플 상한·로그를 대조한다. 쿼리 오류라면 데이터소스와 수집기 준비 상태부터 확인한다.

## 권한과 적용 순서

1. 기존 monitoring Namespace와 플랫폼 워커, ClusterIP, 실제 allocatable·임시 디스크를 확인한다. 각 공식 안정판의 Linux amd64·arm64 인덱스 digest를 [고정 설정](../scripts/monitoring/metrics/bundle.py)에서 관리한다. 새 버전은 두 아키텍처, 사용자·프로브·규칙·Grafana API와 기존 JSON의 호환성을 재검증한다. 단일 프로세스 배포로 불필요한 CRD와 부가 수집기는 제외했다.
2. [Vault 운영 기준](vault.md)에 따라 별도 승인한 플랫폼 VSO 역할로 monitoring의 grafana-runtime Secret만 동기화하는 계약을 준비한다. password와 key는 서로 다른 32바이트 난수의 소문자 64자리 hex를 개행 없이 각각 보관한다. 실제 역할·경로·발급은 후속 승인 대상이다. 기존 업무 승인표와 분리한다. 키 누락, 형식 오류 또는 동일 값이면 기동을 보류한다. 익명·가입을 끄고 기본 권한은 Viewer다. 관리자 계정은 부트스트랩에만 쓰고 조회자는 별도 최소 권한으로 발급한다. 키 교체 시 Grafana DB의 기존 관리자 비밀번호와 암호화 데이터는 자동 회전되지 않으므로 복구·재프로비저닝 계획부터 승인받는다.
3. [NetworkPolicy](https://kubernetes.io/docs/concepts/services-networking/network-policies/)는 같은 peer에서 monitoring과 앱 이름을 함께 검사한다. Grafana → Prometheus 9090, 역방향 Grafana 자체 지표 3000, kube-system DNS TCP·UDP 53만 기본 허용한다. central 관리자 웹과 분리한다. 포트 전체가 허용되므로 같은 포트의 API도 도달 가능하다. Pod 라벨 생성 권한, 다른 정책의 합산, 노드 우회, CNI 초기 허용과 실제 집행을 검증한다. 미확인 시 배포를 보류한다. Ingress·NodePort·공인 LB가 없다.
4. [검토 파일](../kubernetes/metrics/review/)은 Zipkin과 독립적이다. 승인된 저장소와 main 전체 SHA의 깨끗한 검토 사본에서 프로젝트와 Application을 대조한다. 아래 main 명령은 로컬 이력과 동일 입력만 점검한다. 담당자가 승인 증빙을 별도 대조하고 .in은 직접 등록하지 않는다. 기존 Namespace에 전용 프로젝트와 검토된 Application만 수동 등록한다. 자동 Sync·prune·self-heal 및 클러스터 권한이 없다. 정책 집행 → SA·ConfigMap·Service → Prometheus → Grafana 순으로 선택적 수동 Sync하고 각각 Ready와 실제 응답을 확인한다. 설정 해시 변경은 참조 이름과 Pod 교체를 유발한다. Recreate로 종료를 확인한 뒤 하나씩 교체한다. 이전 ConfigMap 정리는 사용 여부와 복원점 보존을 확인한 뒤 별도 승인한다.
5. 승인 후에만 운영자가 `kubectl -n monitoring port-forward --address 127.0.0.1 svc/grafana 13000:3000`과 별도 터미널에서 `kubectl -n monitoring port-forward --address 127.0.0.1 svc/prometheus 19090:9090`을 사용한다. Prometheus 자체 인증이 없으므로 포워딩 RBAC를 제한하고 확인 즉시 닫는다. /-/ready·/targets·/api/health와 네 화면을 대조한다. 포워딩이 Pod 간 정책을 증명하지 않는다.
6. 중단 시 화면·집계 보관 → Grafana → Prometheus → 선택 수집기 순으로 정리한다. 실패 시 추가 Sync를 멈추고 Pending·프로브·OOM·Secret 동기화·DNS·정책·TSDB 로그를 확인한다. 이전 승인 SHA의 검토 사본에서 재검증하고 해당 SHA로 수동 복원한다. 준비 상태, 대상 수, 자동 등록, 대표 쿼리를 다시 대조한다. 휘발 데이터와 UI 변경은 복원되지 않는다.

### 선택안의 승인 조건

- 외부 0600 JSON에 api_ips(승인된 Kubernetes Service 및 실제 API 사설 IPv4 목록)와 nodes(노드 이름 → 사설 IPv4 객체)를 준비한다. 아래 candidate 명령은 로컬에서 별도 검토용 리소스를 출력한다. 주소는 인증 수단이 아니다. 담당자가 실제 대상·소유권·CIDR·SNAT 전후를 확인한다. 변경 때마다 다시 승인한다. 실제 주소나 출력은 공개 저장소에 커밋하지 않는다. 기본 GitOps 경로에 자동 연결하지 않으며 실사용 전 별도 플랫폼 변경 심사를 거친다.
- Prometheus에는 세 업무 Namespace에만 pods list/watch, 지정 노드에만 nodes/metrics get을 검토한다. 상태 수집기는 업무 세 곳과 monitoring의 pods·deployments 및 클러스터 nodes list/watch만 검토한다. Pod 명세와 노드 주소 노출 위험이 있어 평문 환경변수 금지·권한 주체 대조가 선행이다. 별도 관리자가 RBAC를 심사한다. Secret 조회와 nodes/proxy, 임의 프록시, 호스트 파일 접근은 없다.
- 두 수집기의 API 443과 Prometheus → 상태 수집기 8080, 지정 노드 10250, 승인된 업무 8080 송신을 분리한다. Kubelet 인증서의 CA·IP SAN과 서비스 계정 토큰 인가를 확인한다. 실패하면 TLS 검증을 유지하고 보류한다. 증설·노드 변경 후 주소와 허용 대상을 갱신한다.
- 기존 업무 Pod의 수신·송신 정책은 변경하지 않는다. 8080 전체 접근으로 업무 API까지 열릴 수 있으므로 백엔드 규성님과 전용 관리 포트 또는 L7 보호, 예외 필터·Gateway, 서비스별 metrics 이름·라벨·histogram 버킷 및 Hikari 지원을 합의한다. 기존 통신을 보존한 상태로 양방향 시험을 통과하기 전까지 업무 대상 등록을 보류한다.

## 로컬 재현과 시험 근거

[GitOps 도구·스키마 준비](../argocd/README.md#로컬-검사) 후 일반 사용자와 로컬 Docker Compose v2에서 실행한다. scripts/monitoring/metrics는 Zipkin 단위 검사에 중복 발견되지 않도록 패키지로 등록하지 않는다.

```bash
./scripts/check-monitoring.sh
python3 scripts/gitops/capacity.py
kubectl kustomize kubernetes/metrics/runtime
```

변경자는 generator 수정 후 `python3 scripts/monitoring/metrics/bundle.py --generate`로 기본 선언을 갱신하고 차이를 검토한다. 선택 검토에는 `python3 scripts/monitoring/metrics/bundle.py --candidate "$PRIVATE_JSON"`, 승인된 기본본에는 `python3 scripts/monitoring/metrics/bundle.py --main "$APPROVED_MAIN_SHA"`를 쓴다.

- 로컬 공식 바이너리와 Docker로 두 실제 프로세스, 잘못된 로그인 거부, 자동 등록, 시계열 증가, 장애·복원, 잘못된 후보 거부와 원본 복귀, 종료 후 정리를 확인했다. 가속 시험은 2초 간격이며 서울 2개·중앙과 대전 각 1개 합성 대상의 5xx 10%, P95 0.46초, P99 0.492초와 CPU 0.25코어·메모리 64Mi·재시작 2회를 검증한다. 별도 promtool 시험은 5분의 리셋·0·누락과 P50을 포함한다. 합성 수치는 시연용이다.
- AWS·백엔드·클러스터 연동과 실제 네트워크 집행은 미실시다. 선택 설정은 구문·렌더링·권한·스키마만 검사한다.

## 승인 후 일정과 24차

| 2027년 | 확인 계획 |
| --- | --- |
| 1/4~5 | Actions, GitOps, 고정 이미지와 설정 최종 대조 |
| 1/6 | 승인된 첫 AWS 배포, Zipkin 9411, 실제 플랫폼 여유와 수집기 배치 판단 |
| 1/7~8 | 관리 웹·백엔드·AI 1차 연동, 지표·대시보드와 실제 API 로그 비교. 관리 웹·AI 지표는 별도 계약 필요 |
| 1/11 | Kafka 지연, Outbox 미발행, 알림과 수신 채널 준비 |
| 1/12 | 코드 동결 |
| 1/13~15 | 동결본 서비스 연동, HTTP·Kafka 실제 추적 |
| 1/19~20 | k6 부하·복구, P95·P99·지역 영향, 도입 전후 CPU 크레딧·throttling·OOMKilled·누락 비교 |
| 1/21 | 최종 회귀와 증빙 이관 |

24차는 Kafka Exporter의 승인된 그룹·토픽 조회 권한과 별도 Pod, JMX Exporter의 브로커 JVM·접근 제어·에이전트 부하, 애플리케이션 계측의 추가 시계열을 비교한다. 그룹·토픽·파티션별 최신 오프셋과 커밋 차이, 토픽 합계·최대 지연, 브로커 가용성을 분리한다. 커밋 없음은 0으로 치환하지 않는다. 기존 공통 이벤트 코드의 moduta.outbox.pending·oldest.pending·failed와 moduta.event.moved를 실제 노출명으로 대조하고 중복 인스턴스의 같은 원장을 더하지 않는다. 재시도·실패·DLQ 이동과 가장 오래된 미발행 대기 초를 구분한다. ACL·계정·DB를 변경하지 않는다. Alertmanager와 외부 채널은 수신자·임계 지속 시간·해제·중복 방지를 승인 후 검증한다.
