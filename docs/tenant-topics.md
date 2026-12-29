# Tenant와 인프라의 Kafka 연동 계약

**운영 권한은 비활성이다.** 2026년 12월 29일 협의까지 반영한 업무 토픽 8개의 방향·필드·허용값을 [계약 코드](../scripts/gitops/tenant_events.py)에서 관리한다. 업무 이벤트 번호 8개와 계정별 역할을 확정했다. 다음 표는 원본 메시지의 정상 흐름을 나타낸다. [토픽 생성 및 재처리 권한](#토픽-생성과-권한)은 별도로 검사한다.

## 업무 토픽

| 번호와 상태 | 토픽 | 발신 Write | 수신 Read | 키 | 필수 payload | 허용값 | 중복 처리 | 운영 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 확정 EV-TNT-06 | `central.tenant.deployment-requested` | tenant | infra | tenantId | tenantId, jobId, jobType | jobType DEPLOY, TEARDOWN | 동일 작업은 한 번만 실행. 중단·철거 이력 우선 | 비활성 |
| 확정 EV-TNT-07 | `central.tenant.deployment-cancel-requested` | tenant | infra | tenantId | tenantId, jobId, requestedAt | 없음 | 같은 요청은 최초 중단 결과 보존. 별도 요청은 새 eventId 사용 | 비활성 |
| 확정 EV-TNT-08 | `central.tenant.deployment-result-resend-requested` | tenant | infra | tenantId | tenantId, jobId, jobType, requestedAt | jobType TEARDOWN | 기록된 철거 결과만 재전송. 철거 재실행 금지 | 비활성 |
| 확정 EV-INF-01 | `central.infra.deployment-result` | infra | tenant | tenantId | tenantId, jobId, jobType, result, failureReason, checkedAt | jobType DEPLOY, TEARDOWN / result COMPLETED, FAILED | 대기 중인 동일 지자체·작업·종류에 한 번만 반영 | 비활성 |
| 확정 EV-INF-02 | `central.infra.deployment-recovered` | infra | tenant | tenantId | tenantId, jobId, recoveredAt | 없음 | 실패 작업별 최초 유효 recoveredAt 유지. 재배포에는 새 작업 번호 사용 | 비활성 |
| 확정 EV-INF-03 | `central.infra.deployment-cancel-result` | infra | tenant | tenantId | tenantId, jobId, requestEventId, result, failureReason, checkedAt | result CANCELLED, ALREADY_COMPLETED, ALREADY_FAILED, CANCEL_FAILED | 원 중단 요청의 eventId와 작업을 대조해 한 번만 반영 | 비활성 |
| 확정 EV-INF-04 | `central.infra.gateway-routes-verified` | infra | tenant | tenantId | tenantId, endAppliedNo, verifyRound, verificationType, observationId, deploymentEvidenceId, evidenceId, gatewayResults, verifiedAt | verificationType WITH_HISTORY, ZERO_HISTORY, WITHDRAWN_ONLY, NEVER_DEPLOYED, EXPIRED_ONLY (로컬 모의) | 무효화된 증빙의 재수용 금지 | 비활성 |
| 확정 EV-INF-05 | `central.infra.gateway-routes-invalidated` | infra | tenant | tenantId | tenantId, endAppliedNo, verifyRound, evidenceId, reason, invalidatedAt | reason CONFIG_CHANGED, ROLLBACK, POD_REPLACED, HISTORY_ACCESS_CHANGED | 해당 증빙만 무효화. 선도착 이력 유지 | 비활성 |

저장소 루트에서 `python3 scripts/gitops/tenant_events.py candidate`로 비활성 검토용 JSON, `python3 scripts/gitops/tenant_events.py table`로 이 표를 확인한다. [회귀 시험](../scripts/gitops/test_tenant_events.py)은 문서와 생성한 표를 대조하고 실제 계약 입력의 권한·대상·봉투·payload를 바꿔 거부를 확인한다.

## 합의와 구현의 경계

[유형별 계약과 재검증](gateway-regions.md)은 12월 29일 협의에 따른 로컬 대조 기준이다. 확정 표기는 이벤트 번호를 뜻한다. EV-INF-04의 새 필드가 없는 종전 성공 기록은 재사용하지 않는다. EV-INF-05의 `HISTORY_ACCESS_CHANGED`는 [추가 합의](https://github.com/MoDuTa/backend/issues/261#issuecomment-8175111352)에 따른다. 운영 전 생산자와 소비자의 필드, null 처리, 버전 호환성 및 독립 자료 전달 경로를 함께 검증한다.

- [공통 설계](https://github.com/MoDuTa/backend/blob/bd315276c9c6e8114d21d00eb428edd2ab08f600/docs/공통_설계문서.md#L367-L368)와 [Tenant API](https://github.com/MoDuTa/backend/blob/bd315276c9c6e8114d21d00eb428edd2ab08f600/docs/tenant/Tenant_API명세서.md#L2815-L2857)에 기록된 기존 두 번호를 유지한다. 신규 여섯 번호와 방향은 [백엔드 #243](https://github.com/MoDuTa/backend/issues/243), 필수 필드는 [#259](https://github.com/MoDuTa/backend/issues/259)의 합의를 따른다. 검토용 JSON의 `reference`와 봉투의 `eventType`은 동일한 확정 번호를 사용한다. 번호 중복, 같은 발신자의 번호 교환, 반대 방향, 과거 시험용 `simulation:` 값은 거부한다.
- [백엔드 develop의 Tenant 설정](https://github.com/MoDuTa/backend/blob/bd315276c9c6e8114d21d00eb428edd2ab08f600/services/tenant/src/main/resources/application.yaml#L10-L14)에는 세 원본 중 `deployment-requested`만 선언돼 있다. [PR #260의 리스너](https://github.com/MoDuTa/backend/blob/22bf735d37606235b8f3e16baa1e7ca6eba226d5/services/tenant/src/main/java/com/moduta/tenant/infra/event/consume/TenantLifecycleHandler.java#L30-L64)는 EV-INF-01·02를 처리한다. 나머지 발신·수신 코드와 운영 권한은 실제 배포 전에 양측이 대조한다.
- [Gateway 검증 Job](tenant-evidence.md)은 작업별 결과 JSON만 기록한다. `infra-deployer`가 독립 관측 원본과 담당자 최종 승인을 대조한 후 EV-INF-04를 발행한다. `verifiedAt`에는 최종 확인 시각을 사용한다. 설정 변경·롤백·Pod 교체·회원 탈퇴에 따른 무효화와 철거 차단을 먼저 기록한 다음 EV-INF-05를 발행한다. 통지가 실패하거나 전달 여부가 불명확하면 철거를 보류한다.
- [1년 경과로 조회가 막힌 경우](https://github.com/MoDuTa/backend/issues/375#issuecomment-8176049458)는 로컬에서 EV-INF-05의 `HISTORY_ACCESS_CHANGED`로 기존 증빙만 무효화한다. 회원 연결이 남고 기존 차수·전환이 유효하면 같은 차수에서 두 Pod를 다시 검증해 EV-INF-04의 `EXPIRED_ONLY`로 새 증빙을 만든다. 기존 철거 작업에 명시적으로 재승인하고 삭제 직전 API-TNT-34를 다시 조회한다. 이 확장은 백엔드 공통 명세와 연동이 확정될 때까지 모의 검증에만 사용한다.

## 봉투와 예외 처리

[공통 규격 4장](https://github.com/MoDuTa/backend/blob/bd315276c9c6e8114d21d00eb428edd2ab08f600/docs/공통_API·DB규격.md#L93-L124)과 [이벤트 봉투](https://github.com/MoDuTa/backend/blob/bd315276c9c6e8114d21d00eb428edd2ab08f600/common/event/src/main/java/com/moduta/common/event/EventEnvelope.java)를 대조했다.

1. 봉투는 `eventId`, `eventType`, `schemaVersion`, `occurredAt`, `tenantId`, `payload`로 구성한다. `eventId`와 중단 결과의 `requestEventId`는 소문자 하이픈 표기의 UUIDv7이다. 메시지 키와 봉투 및 payload의 `tenantId`는 [지자체 번호 규칙](https://github.com/MoDuTa/backend/blob/bd315276c9c6e8114d21d00eb428edd2ab08f600/docs/tenant/Tenant_기능명세서.md#L246)에 따라 모두 같은 ASCII 숫자 세 자리 문자열(`001`~`999`)이어야 한다. `000`과 정수 `3`은 거부한다. 필드 확장은 단일 계약과 양측 처리를 함께 검토한다. 현재 모의 검사에서는 버전 1과 정의된 필드만 받는다.
2. `occurredAt`, `requestedAt`, `checkedAt`, `verifiedAt`, `invalidatedAt`, `recoveredAt`은 한국 시간대의 ISO 8601 형식이다. 예시는 `2026-12-28T14:00:00+09:00`이다. 오프라인 검사는 초 단위 또는 소수점 이하 1~6자리를 허용하며 시간대 누락·UTC·다른 오프셋을 거부한다. GitOps 내부의 Unix 시각·만료 계산과 Kubernetes 자체 시각은 유지한다.
3. [작업 원장](https://github.com/MoDuTa/backend/blob/bd315276c9c6e8114d21d00eb428edd2ab08f600/docs/tenant/Tenant_ERD.md#L233-L252)의 작업 ID 길이와 내부 API 경로에 맞춰 `jobId`는 영숫자·밑줄·하이픈 1~40자로 검사한다. `endAppliedNo`와 `verifyRound`는 양의 JSON 정수다. 단, 미배포가 입증된 건은 차수 키를 유지하고 명시적 null로 기록한다. [Gateway 검사](../scripts/gitops/tenant_checks.py)에서 두 Pod의 각 9개 필드를 검사한다. 현장 증빙·담당자 확인과 철거 직전 재승인은 따로 대조한다.
4. 결과의 `failureReason` 필드는 항상 포함한다. `EV-INF-01` 완료 시 null, 실패 시 비어 있지 않은 사유가 필요하다. 중단 결과의 세부 규칙은 모의 기준으로 `CANCELLED`·`ALREADY_COMPLETED`는 null, `CANCEL_FAILED`는 사유 필수, `ALREADY_FAILED`는 이전 실패 사유 또는 null을 허용한다. 운영 전 백엔드와 확정한다.
5. 이벤트 번호 순으로 업무 순서를 판단하지 않는다. [상태 검사](../scripts/gitops/tenant_lifecycle.py)는 [중단 요청 대조 기준](https://github.com/MoDuTa/backend/issues/246)에 따라 `tenantId + jobId + requestEventId`를 비교한다. [합의한 중단 결과](https://github.com/MoDuTa/backend/issues/259)는 최초 `result`, `failureReason`, `checkedAt`을 유지한다. 최초 `CANCEL_FAILED` 이후 배포가 완료되거나 재시작해도 같은 요청에 대한 응답은 변하지 않는다. 확정된 배포 결과는 `EV-INF-01`로 별도 재전송하고, 새 중단 요청은 새 `eventId`로 판단한다.
6. EV-INF-02의 장애 해소 시각은 실패 작업별 첫 유효 통지의 `payload.recoveredAt`이다. 중복이나 역순 통지가 먼저 기록한 시각을 바꾸지 않는다. 누락·형식 오류 시 봉투의 `occurredAt`으로 대체하지 않는다.
7. [EV-TNT-08 철거 결과 재요청](https://github.com/MoDuTa/backend/issues/262)은 동일 요청의 `eventId`·기존 `jobId`를 유지하며 `TEARDOWN`에 한정한 일반 업무 이벤트다. 처리 중이면 기다리고 결과가 불명확하면 기록과 자원을 대조한다. 확정된 경우 기존 여섯 필드를 그대로 보낸다. 대기 시간은 실제 연동 측정 후 정한다.

## 토픽 생성과 권한

[합성 목록](../scripts/gitops/tenant_kafka.py)의 `topicInventory`에는 원본 발행자와 수신자가 생성할 토픽 총 **48개**가 있다. 데모 기준은 모두 파티션 3개, 복제 계수 1, 보관 10일이다. 브로커 자동 생성은 끈다. 실제 토픽과 권한은 생성하지 않는다.

- 인프라팀이 EV-INF-01부터 EV-INF-05까지 원본 5개, EV-TNT-06부터 EV-TNT-08까지 수신용 재시도 12개와 DLT 3개를 만든다. 합계 20개다.
- Tenant가 EV-TNT-06부터 EV-TNT-08까지 원본 3개, EV-INF-01부터 EV-INF-05까지 수신용 재시도 20개와 DLT 5개를 만든다. 합계 28개다.
- 원본 하나마다 인프라 수신용은 `.infra-central.retry-1000`, `.infra-central.retry-5000`, `.infra-central.retry-30000`, `.infra-central.retry-300000`, `.infra-central.dlt`를 뒤에 붙인다. Tenant 수신용은 이 접미사에서 `infra-central`을 `tenant-central`로 바꾼다. 배포·철거의 공용 원본은 한 번만 센다.

[TopicProperties](https://github.com/MoDuTa/backend/blob/bd315276c9c6e8114d21d00eb428edd2ab08f600/common/event/src/main/java/com/moduta/common/event/topic/TopicProperties.java)는 파티션 기본값 3, 복제 계수 기본값 -1을 사용한다. [TopicCreator](https://github.com/MoDuTa/backend/blob/bd315276c9c6e8114d21d00eb428edd2ab08f600/common/event/src/main/java/com/moduta/common/event/topic/TopicCreator.java)는 이미 존재하는 토픽의 파티션 수가 다르면 로그를 남기고 계속 사용한다. 운영 승인 후 브로커 기본값부터 점검하고, 메시지 처리 전 개별 토픽의 실제 복제 계수·보관 기간·파티션을 대조한다. 다르면 [기존 운영 절차](../terraform/modules/kafka/README.md#서비스-기동과-토픽-생성)에 따라 보류한다.

### 재시도와 재처리

[RetrySchedule](https://github.com/MoDuTa/backend/blob/bd315276c9c6e8114d21d00eb428edd2ab08f600/common/event/src/main/java/com/moduta/common/event/RetrySchedule.java)과 [TopicAutoConfiguration](https://github.com/MoDuTa/backend/blob/bd315276c9c6e8114d21d00eb428edd2ab08f600/common/event/src/main/java/com/moduta/common/event/topic/TopicAutoConfiguration.java#L49-L68)에 따라 일시적인 수신 실패는 1초, 5초, 30초 뒤 재시도하고 4~10회는 같은 5분 토픽을 재사용한다. 최초 1회와 재시도 10회를 소진하면 DLT로 보낸다. 형식 오류·미지원 버전은 즉시 DLT로 보내며 정상 업무 거절은 재시도와 DLT에서 제외한다. 이 간격은 Kafka 소비에만 적용한다. [배포·철거 GET](tenant-checks.md)은 요청당 3초 이내에 응답해야 하며 같은 요청에서는 자동 재시도하지 않는다. 5xx·통신 오류·시간 초과 시 실행을 보류한다. 이후 별도 요청에서 최신 상태를 확인하고 과거 승인을 재사용하지 않는다. 별도 재조회 간격·횟수, 시계 오차 허용 범위와 EV-TNT-08의 결과 회수 대기 시간은 통합 시험 이후 정한다.

- 일반 계정 `infra.central`은 인프라 원본 5개 Create·Write, Tenant 원본 3개 Read, 인프라 수신용 재시도 12개 Create·Read·Write, DLT 3개 Create·Write만 허용한다. DLT를 읽거나 Tenant 원본을 재발행할 수 없다. Kafka는 `SASL_SSL`·`SCRAM-SHA-512`를 적용하고 HTTP용 내부 토큰과 인증 정보를 분리한다.
- 원인 확인과 별도 승인을 마친 재처리 Job만 `kafka-replay.infra-ops`를 쓴다. 인프라 수신 DLT 3개 Read, 각각에 대응하는 Tenant 원본 3개 Write, 그룹 `infra-central-dlt-replay` Read만 허용한다. [DeadLetterReplayer](https://github.com/MoDuTa/backend/blob/bd315276c9c6e8114d21d00eb428edd2ab08f600/common/event/src/main/java/com/moduta/common/event/replay/DeadLetterReplayer.java#L45-L51)도 그룹에 `-dlt-replay`를 붙인다. 재처리 Job에서 DLT와 원본의 짝을 확인하고 업무 멱등 키를 유지한다. [Outbox 복구](vault-compatibility.md#kafka)는 별도 절차다.

### 소비 그룹 등록 기준과 운영 승인 대기

확정한 일반 소비 그룹은 `infra-central`, `tenant-central`이다. [DeploymentNames](https://github.com/MoDuTa/backend/blob/bd315276c9c6e8114d21d00eb428edd2ab08f600/common/core/src/main/java/com/moduta/common/core/deployment/DeploymentNames.java#L84-L86)와 [공통 기본 설정](https://github.com/MoDuTa/backend/blob/bd315276c9c6e8114d21d00eb428edd2ab08f600/common/event/src/main/java/com/moduta/common/event/EventEnvironmentPostProcessor.java#L24-L36)은 중앙 서비스에 `{서비스명}-central`을 사용한다. [ConsumerTopicNames](https://github.com/MoDuTa/backend/blob/bd315276c9c6e8114d21d00eb428edd2ab08f600/common/event/src/main/java/com/moduta/common/event/topic/ConsumerTopicNames.java)는 재시도와 DLT의 **토픽 접미사**를 만든다. 파생 소비 그룹 ID는 리스너 설정에 따라 별도로 결정된다.

[백엔드 의존성](https://github.com/MoDuTa/backend/blob/bd315276c9c6e8114d21d00eb428edd2ab08f600/gradle/libs.versions.toml#L4)의 Spring Boot 4.2.1이 관리하는 Spring Kafka 4.2.1에서 `SuffixingRetryTopicNamesProviderFactory`를 오프라인으로 대조했다.

- PR #260의 두 리스너처럼 `@KafkaListener`에 토픽만 지정하면 재시도 엔드포인트의 그룹 ID도 null이다. 컨테이너는 기본 그룹을 사용한다. 이 방식을 인프라에 적용하면 `infra-central`만 필요하다.
- 같은 공통 모듈에서 엔드포인트에 `groupId=infra-central`을 명시할 경우 기본 그룹 외에 아래 네 값이 산출된다. [백엔드 #243](https://github.com/MoDuTa/backend/issues/243)의 예시와 일치한다. DLT 리스너의 자동 시작은 꺼져 있다.
  - `infra-central.infra-central.retry-1000`
  - `infra-central.infra-central.retry-5000`
  - `infra-central.infra-central.retry-30000`
  - `infra-central.infra-central.retry-300000`
- 인프라 소비자 구현과 공통 모듈 사용 여부가 정해지지 않아 실제 파생 그룹 ID는 미확정이다. 검토용 JSON의 `infraRetryGroupIds=null`은 확인 전을 뜻한다. 위 예시로 권한을 열지 않는다.

**인프라는 개별 이름으로만 등록한다.** 배포 작업 활성화 전에 유성님이 실행 설정과 리스너별 실제 그룹을 대조해 [권한 목록 #89](https://github.com/MoDuTa/backend/issues/89)에 공유한다. 기본 그룹과 실제로 쓰는 파생 그룹 각각의 이름으로 Read ACL을 등록하고 재처리 그룹과 DLT 읽기, Tenant 원본 재발행이 모두 거부되는지 확인한다. [ACL 회귀 시험](../scripts/gitops/test_tenant_kafka.py)은 `infra-central-dlt-replay`까지 포함하는 `infra-central` 접두사 일괄 허용을 거부한다. 기존 백엔드 서비스의 접두사 정책은 유지한다. 신규 그룹은 과거 이벤트 처리가 필요하고 유효한 커밋이 없을 때만 `earliest`로 시작하고 파티션별 위치를 확인한다.

### 재처리 Job과 공통 도구의 적용 범위

[재처리 Job](vault-infra.md)은 `infra-ops`에서 실행 SA `kafka-replay`와 `app.kubernetes.io/name=kafka-replay`, `app.kubernetes.io/part-of=moduta`, `app.kubernetes.io/component=replay` 라벨을 사용한다. Kafka 계정은 `kafka-replay.infra-ops`다. VSO 인증 SA `vso-kafka-replay`를 실행 SA와 분리하고 전용 Secret을 실행 전에 주입한다. 기본 차단 후 Kafka TCP 9092와 클러스터 DNS UDP/TCP 53만 허용한다. 실제 Job·Secret·ACL은 만들지 않는다.

공통 재처리 도구의 DLT·그룹 이름 규칙은 합의와 일치한다. 다만 [DeadLetterReplayApplication](https://github.com/MoDuTa/backend/blob/bd315276c9c6e8114d21d00eb428edd2ab08f600/common/event/src/main/java/com/moduta/common/event/replay/DeadLetterReplayApplication.java#L32-L64)은 서비스 배포 설정에서 기본 그룹을 얻는다. 기존 Tenant 이미지의 기본 그룹은 `tenant-central`이다. 서비스 이름을 `infra`로 바꿔도 [DeploymentAutoConfiguration](https://github.com/MoDuTa/backend/blob/bd315276c9c6e8114d21d00eb428edd2ab08f600/common/core/src/main/java/com/moduta/common/core/deployment/DeploymentAutoConfiguration.java#L39-L42)이 호출하는 [ServiceModule.of](https://github.com/MoDuTa/backend/blob/bd315276c9c6e8114d21d00eb428edd2ab08f600/common/core/src/main/java/com/moduta/common/core/service/ServiceModule.java#L11-L50)에 해당 중앙 모듈이 없어 현재 구현 그대로는 기동할 수 없다.

인프라용 실행 경로를 공통 도구가 지원할지 별도 구현할지 후속 협의한다. 어느 경우든 실행 전 승인과 세 원본의 허용 목록을 대조하고 `--topic`별로 원본과 DLT의 짝을 제한한다. [기존 ACL 기준](../terraform/modules/kafka/README.md#토픽과-컨슈머-그룹별-acl)에 따라 재처리 계정의 허용·거부와 장애 후 중복 실행 방지를 승인 후 시험한다.
