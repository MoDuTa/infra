# Kafka 소비 지연과 Transactional Outbox 미발행 대응

WBS 4.3.2.2.3·4.3.2.2.4의 로컬 개발·시험 범위다. [기본 Prometheus·Grafana](monitoring-prometheus-grafana.md)는 자체 수집을 유지하고 대시보드 두 개만 추가한다. 장애 경보와 외부 수집은 별도 [검토본](../scripts/monitoring/metrics/stream/review.py)에 있다. EKS·EC2 연결, 외부 수신, 실제 장애 복구는 승인 대기다.

```mermaid
flowchart LR
  subgraph L["로컬 실프로세스 및 합성 업무"]
    S["반납 시험 서비스"] --> O["PostgreSQL Outbox"] --> R["Relay"] --> K["Kafka"] --> C["중앙 소비자"]
    K -->|메타데이터와 오프셋| E["읽기 전용 수집기"]
    O --> F["시험용 Actuator 형식"]
    E --> P["Prometheus"]
    F --> P
    P --> G["Grafana"]
    P --> A["Alertmanager"] --> M["격리 모의 수신기"]
  end
  B["승인 후 서비스 Actuator"] -.-> P
  A -.-> D["승인 후 담당 채널"]
```

```mermaid
flowchart TD
  A["장애 조건 지속"] --> B["수신 담당자가 시각과 범위 확인"]
  B --> C{"수집 정상인가"}
  C -->|아니오| D["수집기와 경로 복구 후 재관측"]
  D --> B
  C -->|예| E["담당 서비스 및 인프라 복구"]
  E --> F["원장과 Kafka 커밋 및 업무 결과 대조"]
  F --> H{"누락·중복 없이 처리 진전"}
  H -->|아니오| E
  H -->|예| I["해제 통지와 정합성 확인 기록"]
  I -->|재발| A
```

## 수집기 선택과 승인 범위

| 방식 | 중단 시 지연·연결 판정 | 권한·실행 부담과 검증 |
| --- | --- | --- |
| 일반 Kafka Exporter | 그룹·토픽·파티션, 중단 후 남은 커밋 조회 가능. 누락·리밸런스 표현은 제품별 차이 | 별도 Pod와 이미지 관리, 그룹 열거 범위·ACL 확인 필요. 브로커 JVM 변경 없이 컨테이너 시험 가능 |
| JMX Exporter | 브로커 내부 상태에 유리. 커밋과 양 끝 위치 대조에는 별도 소스 필요 | 계측 에이전트나 JMX 포트와 인증·JVM 부하 검증 필요. 브로커 시험 조건 변경 |
| Micrometer | 실행 중인 소비자와 Relay의 관점. 중단된 소비자 표본은 소실 | 추가 Pod 없음. 관리 경로 보호, 클라이언트 버전·라벨 통제 필요. 로컬 Mileage에서 일부 확인 |
| 선택한 [AdminClient](../scripts/monitoring/metrics/stream/collector.py) | 실제 파티션·시작·끝·커밋과 그룹 상태를 대조. 소비자와 독립. 연결 불가와 불완전 분리 | 별도 75m/128Mi Pod 하나, 기존 잠금 파일 재사용. 승인 목록만 조회. 기존 리스너와 로컬·CI KRaft에서 시험 가능 |

- [Kafka 권한 표](https://kafka.apache.org/42/security/authorization-and-acls/)와 [클라이언트 API](https://docs.confluent.io/platform/current/clients/confluent-kafka-python/html/index.html)를 기준으로 전용 계정에 클러스터 Describe, 승인한 원본·재시도·DLT Topic과 그룹의 정확한 이름별 Describe만 검토한다. DescribeCluster, Metadata, ListOffsets, DescribeGroups, OffsetFetch의 실제 버전별 허용·거부를 시험한다. Read로 본문 소비, 그룹 참여, 오프셋 변경, Write·Create·Alter·Delete와 전체 목록 조회 권한은 요청하지 않는다. 승인되지 않은 대상이나 인증 실패는 보류한다.
- 데모 [Kafka 사양](../terraform/modules/kafka/README.md)은 단일 t3.medium KRaft 제안이다. 로컬은 기존 4.4.0·PostgreSQL 16.16 고정 이미지, 수집기는 Python 3.13·[confluent-kafka 2.16.2 해시](../scripts/kafka-outbox/requirements.lock)를 사용한다. 운영 후보 버전·TLS·ACL의 호환성은 별도 검증한다. 자체 [Dockerfile](../scripts/monitoring/metrics/stream/Dockerfile)은 scripts를 빌드 컨텍스트로 사용한다. 검토본에는 승인한 저장소의 불변 digest가 필요하다. CI는 임시 로컬 이미지만 사용한다.
- [공식 Alertmanager 이미지](https://hub.docker.com/r/prom/alertmanager) v0.35.1, 멀티아키텍처 digest `sha256:4e3d029e69c7f61dd53a2b31a3dc427a2b81736cffca185c0854075e07969e36`. 로컬과 검토본은 두 컨테이너 모두 UID/GID 65534, 모든 capability 제거, 읽기 전용 루트, 클러스터 리스너 해제다. 버전 변경 시 linux/arm64·amd64, 실행 사용자, amtool, 전송·해제 재검증이 필요하다.

## 해석 기준

[백엔드 기준 커밋](https://github.com/MoDuTa/backend/tree/a9fa8e8c53c53684b619fe7b6eeb8ecc17d9a5ec/common/event/src/main/java/com/moduta/common/event)과 로컬 Mileage의 `/actuator/prometheus`를 대조했다. 합성 실패 입력으로 DLT 이동도 확인했다. 아래 네 개의 노출명은 이 실행에서 확인했고 retry 라벨값은 코드·합성 시험 기준이다.

| Micrometer → 노출명 | 타입·단위 | 발생 조건과 라벨 |
| --- | --- | --- |
| moduta.outbox.pending → moduta_outbox_pending | Gauge, 건 | Outbox 활성 서비스의 현재 PENDING. 자체 추가 라벨 없음 |
| moduta.outbox.oldest.pending → moduta_outbox_oldest_pending_seconds | Gauge, 초 | 가장 이른 created_at 기준 경과, 대기 없을 때 0 |
| moduta.outbox.failed → moduta_outbox_failed_total | Counter, 회 | Relay가 영구 실패로 포기한 누적 발생. 현재 FAILED 행 수는 별도 대조 |
| moduta.event.moved → moduta_event_moved_total | Counter, 회 | 성공한 첫 이동부터 목적지 topic과 to=retry 또는 dlt. 실패한 이동은 증가하지 않음 |
| moduta.kafka.partition.mismatched | 명세만 확인 | TopicCreator의 설정값 비교 로그와 구분. 원본 대비 실제 파생 토픽 개수를 수집기 Gauge moduta_kafka_partition_mismatch로 직접 비교 |
| Kafka 발행 시도 오류 | 전용 노출명 미확인 | 연결 불가와 장기 대기를 독립 감시. 발행 시도 실패량·이동 실패량은 미확인. Relay의 포기 증가량으로 대체하지 않음 |

application.yaml 기준 Outbox 활성 서비스는 account, bike, billing, field-ops, integration, mileage, notification, payment, policy, prediction, rental-regional, report, settlement, station, tenant다. 실제 프로필·스키마·Deployment 매핑을 승인 후 고정한다. 업무 수집은 기존 central·region-001·region-002의 허용된 서비스에 한정한다. 중앙 Rental, 서울·대전 Rental은 namespace와 region이 다르다. 중앙 Mileage의 서울 원본 구독도 중앙 소속이다. [Zipkin 지역 라벨](monitoring-zipkin.md)로 대상이 늘지 않는다.

- 같은 환경·Namespace·서비스·지역에서 한 원장을 공유하는 경우에만 Pod별 Gauge의 max를 사용한다. 두 Pod의 10과 10은 10이다. 스크랩 시차로 과대 추정할 수 있다. 다른 원장은 분리하고 같은 범위에 원장이 둘 이상이면 식별 계약 전 집계를 중지한다. 발행 전 대기와 발행 후 소비 지연은 합산하지 않는다. 운영 DB 수집기·계정을 추가하지 않는다.
- Counter는 Pod별 5분 increase 후 합산한다. 재기동 초기화·샘플 보간으로 소수도 가능하다. 같은 인스턴스를 두 번 등록하지 않는다. 첫 표본 전에는 자료 없음이다. 5분 전 같은 시계열이 없고 현재 양수면 first_seen에 따로 표시한다. 첫 DLT 1건 누락을 피하지만 재시작·수집 공백 후 기존 값 재관측도 가능해 신규 건수로 확정하지 않는다. 첫·마지막 표본 사이에 관측하지 못한 실패는 복원할 수 없다.
- `moduta_kafka_log_start`, `log_end`, `committed`, `lag`는 같은 접두어의 위치·건수 Gauge다. 시작 ≤ 커밋 ≤ 끝일 때만 끝 − 커밋을 쓴다. 여러 요청의 근접 표본이며 트랜잭션·삭제·압축에 따라 실제 처리할 업무 건수와 다를 수 있다. main·retry·replay 그룹을 분리해 그룹·토픽별 sum/max를 기록한다. 그룹이 EMPTY라도 유효 커밋은 측정한다. STABLE은 연결을 뜻하며 실제 처리 진전은 커밋으로 확인한다.
- 미등록·신규 그룹, 미커밋, 범위 초과, 보존 만료, 리밸런싱, 권한 거부, 메타데이터·파티션 일부 실패는 reason과 함께 표시한다. 한 구독이라도 불완전하면 전체 승인 목록의 Lag 집계를 보류한다. 원시 표본은 진단용이다. 마지막 완전 수집은 last_success_seconds, 최신 시도는 sample_seconds다. 표본 90초 초과나 수집기 중단 시 집계하지 않는다. 브로커 연결 불가는 경로·DNS·TLS도 점검해야 하며 브로커 프로세스 종료로 단정하지 않는다.
- 확인한 예는 `001.rental.ride-ended`와 `mileage-central`이다. 목적지는 원본 뒤에 `.mileage-central.retry-1000`, `retry-5000`, `retry-30000`, `retry-300000` 또는 `dlt`를 붙인다. 소비 재시도는 1초·5초·30초·5분 7회로 총 10회다. 실제 파생 그룹 ID는 토픽 이름에서 추정하지 않는다. 등록 전에는 파티션 수만 대조한다. 재처리 전용 그룹은 별도 승인한다. DLT 소비자·처리 원장이 없을 때 잔여 건수, 최장 미처리 시간, 완료 여부는 확인 불가다. 정상 업무 거절은 제외한다.
- Outbox의 일시적 오류는 10회 후에도 PENDING일 수 있다. 영구 오류, 재시도 이동, DLT 이동, 업무 결과를 대조한다. EV-COM-01 발행, 파티션 변경, 오프셋 초기화, 자동 재발행은 없다.

## 대시보드와 알림

기존 네 화면에 [Kafka와 Outbox](../kubernetes/metrics/runtime/moduta-stream.json), [장애 현황과 복구](../kubernetes/metrics/runtime/moduta-incidents.json)를 자동 등록한다. KST 최근 30분, 30초 수집·갱신이다. 환경 → 중앙·서울·대전 → Namespace → 서비스 → 소비 그룹 → 토픽 → 파티션 순으로 좁힌다. 단계별 집계에 남아 있는 라벨에만 필터가 적용된다. 브로커·노드는 전역이다. 중앙 Mileage와 발행 지역을 교차 조회할 때 필터를 바꾼다. Pod별 수집·로그 위치, 최대 지연, 발행 대기, 이동을 순서대로 확인한다. 장애 화면은 현재 firing과 5분 전 대비 소멸 후보를 보여 준다. 영구 이력은 없으며 무트래픽·분모 0·미수집은 정상 수치로 해석하지 않는다.

[경보 정의](../scripts/monitoring/metrics/stream/policy.py)의 운영 **초기 제안**이다. 연속 지속이 필요하다. 요청량은 저빈도 오탐을 줄이고 5분은 배치·롤아웃과 재시도 간격을 고려한 값이다. 긴 대기는 최대 재시도 간격, 노드는 15% 예비 여유, 블록은 512MB 목표보다 앞선 경고를 기준으로 한다. Lag는 부하 시험에서 처리율·허용 지연으로 환산해 재승인한다.

| 경보 | 등급 | 관측 조건 | 지속 |
| --- | --- | --- | --- |
| ObserverDown, GrafanaDown, AlertmanagerDown, PrometheusDown, StateDown, ResourceDown | Critical | 대상 실패 또는 job 전체 소실 | 2분 |
| ObserverStale, MissingSnapshot, MetadataUnknown | Warning | 수집 응답 중 표본 만료·누락 또는 메타데이터 접근 이상 | 2분 |
| KafkaUnavailable | Critical | 최신 표본에서 브로커 연결 실패 | 1분 |
| OffsetUnknown | Warning | 부분 조회·커밋·보존 범위·리밸런스 등 오류 | 3분 |
| PartitionMismatch | Critical | 원본과 파생 파티션 수 차이 존재 | 2분 |
| Lag / LagCritical | Warning / Critical | 그룹별 100 / 1,000 이상 | 5분 / 2분 |
| LagGrowing / ConsumerIdle | Warning | 5분 순증 및 잔량 / 잔량이 있는데 비활성 또는 5분 커밋 불변 | 5분 |
| Skew | Warning | 토픽 최대 100 초과 및 평균의 2배 초과 | 5분 |
| PendingGrowing / PendingOld | Warning / Critical | 5분 순증 및 잔량 / 최장 300초 초과 | 5분 / 2분 |
| PendingResidual | Warning | 최신 표본에서 브로커 연결 가능, 현재 PENDING과 최근 15분 최솟값 모두 양수 | 15분 |
| Abandoned / DeadLetter | Critical | 5분 포기 증가 / DLT 증가 또는 양수 첫 관측 | 1분 |
| RetryBurst | Warning | 5분 재시도 이동 20회 이상 | 2분 |
| BackendDown / SeriesMissing / OutboxIncomplete | Warning | 대상 실패 / 승인 서비스 또는 필수 지표 소실 / 개별 Pod 지표 불완전 | 2분 / 3분 / 3분 |
| High5xx / SlowP95 | Warning | 5분 50요청 이상에서 5xx 5% 초과 / P95 1초 초과 | 5분 |
| ReplicaShortage / NotReady | Warning | 가용 복제본 부족 / Ready 거짓 | 5분 |
| RestartBurst / OutOfMemory | Warning | 5분 3회 이상 / OOMKilled와 재시작 증가 동시 관측 | 2분 / 1분 |
| NodeNotReady / DiskPressure | Critical | Ready 아님 / 디스크 압박 | 3분 |
| CpuPressure / MemoryPressure | Warning | 노드 가용량 대비 85% 초과 | 10분 |
| StoragePressure | Warning | TSDB 블록 400MB 초과. WAL·head 제외 | 5분 |
| NotificationPath / ReceiverFailure | Critical | 발견된 Alertmanager 0 또는 송신 오류 증가 / 알림 실패 증가 | 2분 / 1분 |

Prometheus가 수집기에 접근할 수 없으면 `ObserverDown`, HTTP는 응답해도 표본 시각이 누락되거나 만료되면 `ObserverStale`로 구분한다. 두 경우 모두 브로커 판정을 보류한다. `KafkaUnavailable`과 `PendingResidual`은 브로커 상태를 보고한 동일 수집기(`environment`, `job`, `instance`)가 응답하고 표본 나이가 운영 90초 미만(격리 시험 8초 미만)일 때만 판정한다.

표본이 다시 유효해지면 `PendingResidual`의 지속 시간을 처음부터 센다. `PendingOld`와 `PendingGrowing`은 브로커 관측 여부와 무관하게 평가한다. 경보 해제 후에도 실제 Relay 발행 재개와 업무 원장 복구를 별도로 확인한다.

배포 직후에는 프로브·기동 시간과 대조한다. 관리 포트나 경로가 미승인인 대상은 활성화하지 않는다. 정상 종료 전 승인 대상을 해제하고 감시 공백 시간을 기록한다. Prometheus 자체 중단, Alertmanager 전체 중단, 수신 채널 전면 장애는 같은 경로로 전파할 수 없어 별도 외부 가용성 점검이 필요하다. HTTP 경로 허용 목록·버킷 미노출로 일부 요청이 빠질 수 있다. 요청 로그와 대조한다.

## 전달과 복구

[Alertmanager 설정](../scripts/monitoring/metrics/stream/routing.py)은 환경·Namespace·서비스·담당·소비 그룹·종류·경보명·등급으로 묶는다. 같은 그룹의 LagCritical만 하위 Lag를 억제한다. 원인이 다른 수집 장애나 지역 장애는 독립 통지한다. [라우팅 규칙](https://prometheus.io/docs/alerting/latest/configuration/) 기준 group_wait / group_interval / repeat_interval은 30초 / 5분 / 4시간, 로컬은 1초 / 3초 / 30초다. send_resolved를 켜고 5xx에는 전송 제한 시간과 Alertmanager 재시도를 적용한다. 연결이 복구돼도 영구 보관이나 정확히 한 번 전송을 보장하지 않는다.

| 역할 | 인지·처리 | 해제 확인 |
| --- | --- | --- |
| 인프라 | Warning은 추세와 배치, Critical은 즉시 브로커·노드·수집·전달 경로 확인 | 독립 관측과 수신 기록 대조 |
| 백엔드 서비스 | 그룹·원장·Relay·오류율과 영향 지역 확인 | 누락·중복·잔여 확인 후 업무 결과 인계 |
| AI·관리자 웹 | 연계 장애 시 해당 화면·요청 결과 확인. 전용 경보는 별도 계약 | 기능 정상화 확인 |
| 장애 확인·복구 확인 역할 | 수신자가 최초 시작 시각과 담당 범위를 기록 | 복구 확인자가 종료 시각과 대조 결과를 별도 승인 |

1. 통지의 시작 시각·등급·관측값·지속 시간·영향·대응 링크를 확인한다. 수신 기록의 StartsAt과 EndsAt을 KST로 변환한다. 유사 경보는 같은 시작 시각으로 묶고 새 시작 시각이면 재발로 기록한다.
2. up, 최신 시도·마지막 성공, 수집 오류, 승인 인벤토리부터 본다. 수집 실패면 정상 판정을 멈추고 서비스 발견·접근 정책·TLS·ACL·대상 한도를 점검한다. 경보가 사라지거나 해제 통지만 온 상태에서는 복구를 확정하지 않는다.
3. 발행 대기면 Relay와 연결·DB 트랜잭션을, 소비 지연이면 그룹·할당·파티션별 커밋·재시도 목적지를 대조한다. 브로커 중단 시 보존 볼륨·KRaft·토픽과 이전 커밋부터 확인한다. 읽을 수 없는 범위는 원본 원장과 별도 복구한다. [반납 복구 절차](../scripts/kafka-outbox/recovery.md)를 따른다.
4. 승인된 담당자가 Redis 재고·예약 캐시, DB 반납·재고·적립 원장, Outbox 상태, Kafka 커밋 진전과 최종 잔액을 같은 시험 범위에서 대조한다. 중복 반납으로 추가 적립이 없어야 한다. FAILED·DLT는 원인 제거와 멱등성·재처리 이력을 검토한 뒤 별도 승인한다.
5. 두 번 이상 정상 수집, 지연 감소와 잔량 해소, 업무 일치, 해제 수신을 확인한다. 시험 종료 시에는 계획된 종료와 재발을 분리 기록한다.

## 플랫폼 요구량과 승인 판단

[용량 계산](../scripts/gitops/capacity.py)의 platform 한 대 t3.large에서 시스템 유보 후 1,600m / 6,656Mi / 29슬롯이다. CPU는 m, 메모리는 Mi 단위다. limits는 동시 상한의 합이다. 중첩 행은 정상적인 Recreate보다 보수적인 교체 피크다.

| 구성 | requests CPU / 메모리 | limits CPU / 메모리 | Pod | 남은 CPU / 메모리 / 슬롯 | 증분 부하 |
| --- | --- | --- | --- | --- | --- |
| 기존 Zipkin·Prometheus·Grafana | 1450 / 4112 | 5850 / 8808 | 15 | 150 / 2544 / 14 | 기준 |
| 수집기 | 1525 / 4240 | 6100 / 9064 | 16 | 75 / 2416 / 13 | K |
| Alertmanager | 1500 / 4240 | 6050 / 9064 | 16 | 100 / 2416 / 13 | A |
| 둘 다 | 1575 / 4368 | 6300 / 9320 | 17 | 25 / 2288 / 12 | K+A |
| kube-state-metrics 포함 | 1625 / 4496 | 6500 / 9576 | 18 | −25 / 2160 / 11 | K+A+S |
| 전체 + 수집기 교체 중첩 | 1700 / 4624 | 6750 / 9832 | 19 | −100 / 2032 / 10 | 2K+A+S |
| 전체 + Prometheus 교체 중첩 | 1875 / 5520 | 7250 / 11624 | 19 | −275 / 1136 / 10 | 수집·규칙 최대 2배 |
| 전체 + 세 구성과 Prometheus·상태 수집기 추가 중첩 | 2100 / 6032 | 8100 / 12648 | 23 | −500 / 624 / 6 | 2K+2A+3S, Prometheus 2개 |
| 최대 10대 중 플랫폼 2대, 전체 | 1625 / 4496 | 6500 / 9576 | 18 | 825 / 4504 / 20 및 750 / 4312 / 20 | K+A+S |
| 상태 수집기 제외, 수집기 장애 시 중첩 | 1650 / 4496 | 6550 / 9576 | 18 | −50 / 2160 / 11 | 2K+A |

- K는 30초마다 클러스터·토픽 조회와 승인 그룹별 상태·커밋·양 끝 위치 조회다. 예를 들어 원본 1개와 파생 5개, 원본 3파티션만 위치 승인 시 정상 표본은 상태·시각 4, 토픽·비교 11, 파티션 15로 약 30개다. 한 번 더 실행하면 요청과 시계열이 늘어난다. 파생 포함 96개 행, 위치 512파티션을 상한으로 둔다. 실제 조회 지연·부하와 90초 만료를 측정해 더 좁힌다.
- A는 수신·실패 차원과 활성 경보에 따라 변한다. 128Mi emptyDir, 24시간 알림 로그 보존 제안이며 교체 시 손실된다. S는 상태·노드·업무 Pod 규모에 비례한다. A와 S는 Kafka 직접 부하가 없다. 기존 Prometheus는 6시간·512MB 블록 목표, emptyDir 2Gi, Grafana 256Mi 및 임시 32Mi다. Prometheus 중첩 시 저장과 조회가 각각 늘어난다. 추가 PVC는 없다.
- 민감도 예로 K 30개, A 20개, 업무 30개 Pod의 세 지표 90개와 목적지 60개, 기록·경보 300개를 가정하면 500시계열, 30초마다 약 500표본, 6시간 36만 표본이다. 2바이트 가정으로 블록 약 0.72MB 추가다. 기존 선택안의 상태·업무 확장과 WAL·인덱스·재시작 변동은 별도다. 실제 값은 head 시계열, scrape_duration_seconds, CPU 크레딧·throttling, 메모리·OOM, 디스크 및 브로커 지연으로 재산정한다.
- 둘만 추가해도 CPU 여유가 작다. 전체 구성은 단일 노드에 들어가지 않는다. 교체는 기존 Pod 종료 확인 후 순차 진행하며 단일 수집기 중단 구간은 독립 감시한다. 대상·라벨 제한, 수집·갱신 주기 조정, 선택 수집기 분리 또는 기존 자원 재사용 후 다시 측정한다. 주기를 늘려도 requests 부족량은 그대로다. 최대 워커 행은 배치 예시이며 워커 장애 후 한 대에 전체를 복구할 수 없다. 기존 requests와 유보량을 낮추지 않는다.
- 기본 EKS 5대, 최대 10대, Kafka EC2 1대, NAT Gateway 2개, EIP 2개, S3 Gateway Endpoint 1개와 공유 내부 ALB를 유지한다. 72시간 세전 267.78 USD 신청 견적은 그대로다. 추가 로그·통신·저장 비용과 증설은 별도 실측·승인한다. 개인 프리티어는 사용하지 않는다.

## 승인과 재현

1. 인프라팀이 승인할 항목은 전용 Kafka 계정·최소 ACL, 실제 SG 경로, VPC CNI 정책 집행과 거부 대조, 노드 실측, 이미지 digest, 임계값, 수신 역할·채널·교대, 장애 시 독립 확인 수단이다. 실제 EKS·Vault·배포 작업은 별도다.
2. 백엔드 담당자와 확인할 항목은 배포 이미지별 관리 포트와 경로 인증·히스토그램, 환경별 원장 경계, 실제 retry·replay 그룹 ID, 전용 발행·이동 오류 지표, DLT 잔여·최장 대기·재처리 이력 대조다. 공통 모듈의 파티션 지표 추가 시 중복 경보를 피한다.
3. [실행 입력](../scripts/monitoring/metrics/bundle.py)은 기존 AppProject의 monitoring 네임스페이스 자원만 허용한다. 자동 동기화·클러스터 권한을 추가하지 않는다. 신규 검토본은 기존 선택안에서 파생한 **대체본**이다. 기본본과 중복 적용하지 않는다. ClusterIP와 Prometheus에서 들어오는 9404·9093만 추가하고 새 두 Pod의 송신은 모두 차단한다. 9092와 업무 8080도 열지 않는다. 업무·관리 경로가 8080을 공유하므로 관리 포트 분리 또는 경로 보호 후 양방향 정책를 재검토한다. 기존 Zipkin 정책은 유지한다. 승인 전 이 검토본을 동기화하면 수집 실패가 예상된다.
4. 수집기에는 승인 후 Vault로 공급할 `observer-runtime` Secret의 `client.json`을 읽기 전용으로 참조한다. 필드는 bootstrap.servers, security.protocol(SASL_SSL), sasl.mechanism(SCRAM-SHA-512), sasl.username, sasl.password다. CA 신뢰·호스트 검증과 DNS·브로커 경로는 승인 후 확인한다. 후보는 무발송 수신기를 사용한다. 별도 `--delivery-contract`는 Vault에서 동기화할 `alertmanager-receivers` Secret의 infra·backend × warning·critical 네 키를 /run/notify에 마운트하는 계약과 Discord webhook_url_file 검토 설정이다. 채널별 승인, 송신 제한, 교체·폐기와 재기동 절차를 검증하기 전에는 연결하지 않는다. Actions의 Webhook은 재사용하지 않는다.
5. [기존 준비 절차](monitoring-prometheus-grafana.md#로컬-재현과-시험-근거)에서 고정한 스키마, Python, kubectl, Docker와 비루트 로컬 사용자가 필요하다. 다음 명령은 각각 기존 회귀 검사와 신규 격리 시험이다.

```bash
./scripts/check-monitoring.sh
./scripts/check-kafka-monitoring.sh
```

로컬은 임시 볼륨·격리 네트워크와 loopback 임의 포트만 사용한다. 승인 전 로컬 검토 파일은 `PYTHONPATH=scripts/monitoring/metrics python3 -m stream.review "$INPUT" "$NEW_DIR"`로 새 디렉터리에 생성한다. 입력은 기존 api_ips·nodes, image(승인 digest), expected 목록 [Namespace, 서비스, Outbox 활성 여부], inventory 목록 [Namespace, 서비스, 원본 그룹, 원본 토픽, 파생 접미사별 그룹 맵]이다. 네 재시도 접미사와 dlt 키가 필요하다. 그룹 값 null은 파티션 비교만 뜻한다. [시험 입력 예시](../scripts/monitoring/metrics/stream/exercise.py)는 운영 승인 목록과 분리한다. `kubectl kustomize "$NEW_DIR"`로 오프라인 렌더링만 한다.

| 로컬 시험 | 성공 근거 |
| --- | --- |
| 1·2 정상과 소비자 정지 | PostgreSQL 반납과 시험 Relay, 실제 Kafka 3파티션 커밋. 대기 0을 유지하며 Lag 0→1→2→5→0. 재기동과 중복 처리 시 적립 1회 |
| 3·4 브로커와 발행 | 브로커만 정지, 11번째 실패 시 PENDING 유지, 생성 시각 기준 대기, 같은 볼륨 복구 후 시험 재시도 시각만 앞당겨 재발행. 영구 오류는 마지막 실패를 합성해 포기 증가 확인 |
| 5 재시도와 DLT | 시험 생산자가 실제 목적지 ACK 이후에만 이동 Counter를 노출. 전송 실패와 잔여 미확인 구분. 백엔드 전체 재시도 주기 시험은 별도 |
| 6·7 수집과 지역 | 수집기만 중단 시 위치 자료 소실·재수집. 동일 원장 두 Pod와 대전의 합성 정상값, 중앙 소비자 구분 |
| 8 알림 | 실제 Alertmanager → 로컬 모의 수신기, 최초 503 이후 같은 시작 시각으로 재시도, 중복 억제·등급 전환·동시 장애·해제·재발 |
| 9 플랫폼 | promtool 합성 표본으로 5xx·무트래픽·P95·Pod·노드·누락·지속 시간과 정상 롤아웃 확인. 기본 무경보 구성은 별도 단위 시험 |

로컬은 수집·평가 1초, 지연 2/5건, 최장 대기 4초 초과, 이동·포기 창 30초, 재시도 2회, 표본 만료 8초, 지속 3초(기동 여유가 필요한 Down·SeriesMissing은 12초)로 가속한다. 실사용 임계값을 대체하지 않는다. 백엔드 실제 서비스의 기존 반납 통합 시험과 이 시험의 합성 업무·Actuator 형식은 구분한다.

승인 이후 1/6에 경로·CNI·배치, 1/7~8에 실제 API·Actuator, 1/11에 시험 그룹·원장을 사용한 중단과 복구·승인 채널 해제 수신을 확인한다. 중단 전 영향 범위와 복구 지점을 승인받고 운영 그룹은 건드리지 않는다. 1/12 동결, 1/13~15 추적 대조, 1/19~20 부하 전후 비교와 1/21 증빙 이관은 [일정](monitoring-prometheus-grafana.md#승인-후-일정과-24차)을 따른다. 실행 SHA·버전·시각·집계·결론만 남긴다. 원문 메시지·키·업무 식별자·예외·SQL·토큰·URL 비밀값과 개인 정보를 제거하고 화면을 육안 검토한 뒤 접근 제한된 저장소 밖에 체크섬과 함께 보관한다.
