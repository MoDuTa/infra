# Tenant와 인프라의 Kafka 연동 계약

**운영 권한은 비활성이다.** 2026년 12월 28일 협의한 업무 토픽 8개의 방향·필드·허용값을 [계약 코드](../scripts/gitops/tenant_events.py)에서 관리한다. 다음 표의 Read와 Write는 각 주체에 필요한 최소 작업이다. 실제 계정과 소비 그룹은 미지정이며 권한을 부여하지 않는다.

## 업무 토픽

| 번호와 상태 | 토픽 | 발신 Write | 수신 Read | 키 | 필수 payload | 허용값 | 중복 처리 | 운영 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 확정 EV-TNT-06 | `central.tenant.deployment-requested` | tenant | infra | tenantId | tenantId, jobId, jobType | jobType DEPLOY, TEARDOWN | 동일 작업은 한 번만 실행. 중단·철거 이력 우선 | 비활성 |
| 제안 EV-TNT-07 | `central.tenant.deployment-cancel-requested` | tenant | infra | tenantId | tenantId, jobId, requestedAt | 없음 | 같은 요청은 최초 중단 결과 보존 제안. 별도 요청은 새 eventId 사용 | 비활성 |
| 제안 EV-TNT-08 | `central.tenant.deployment-result-resend-requested` | tenant | infra | tenantId | tenantId, jobId, jobType, requestedAt | jobType TEARDOWN | 기록된 철거 결과만 재전송. 철거 재실행 금지 | 비활성 |
| 확정 EV-INF-01 | `central.infra.deployment-result` | infra | tenant | tenantId | tenantId, jobId, jobType, result, failureReason, checkedAt | jobType DEPLOY, TEARDOWN / result COMPLETED, FAILED | 대기 중인 동일 지자체·작업·종류에 한 번만 반영 | 비활성 |
| 제안 EV-INF-02 | `central.infra.deployment-recovered` | infra | tenant | tenantId | tenantId, jobId, recoveredAt | 없음 | 기존 실패 작업별로 기록. 재배포에는 새 작업 번호 사용 | 비활성 |
| 제안 EV-INF-03 | `central.infra.deployment-cancel-result` | infra | tenant | tenantId | tenantId, jobId, requestEventId, result, failureReason, checkedAt | result CANCELLED, ALREADY_COMPLETED, ALREADY_FAILED, CANCEL_FAILED | 원 중단 요청의 eventId와 작업을 대조해 한 번만 반영 | 비활성 |
| 제안 EV-INF-04 | `central.infra.gateway-routes-verified` | infra | tenant | tenantId | tenantId, endAppliedNo, verifyRound, gatewayResults, evidenceId, verifiedAt | 없음 | 무효화된 증빙의 재수용 금지 | 비활성 |
| 제안 EV-INF-05 | `central.infra.gateway-routes-invalidated` | infra | tenant | tenantId | tenantId, endAppliedNo, verifyRound, evidenceId, reason, invalidatedAt | reason CONFIG_CHANGED, ROLLBACK, POD_REPLACED | 해당 증빙만 무효화. 선도착 이력 유지 | 비활성 |

저장소 루트에서 `python3 scripts/gitops/tenant_events.py candidate`로 비활성 검토용 JSON, `python3 scripts/gitops/tenant_events.py table`로 이 표를 확인한다. [회귀 시험](../scripts/gitops/test_tenant_events.py)은 문서와 생성한 표를 대조하고 실제 계약 입력의 권한·대상·봉투·payload를 바꿔 거부를 확인한다.

## 합의와 구현의 경계

- **확정 번호**는 [공통 설계](https://github.com/MoDuTa/backend/blob/ffdf86abfd0df041ff51145f16f02991e24ccef5/docs/공통_설계문서.md#L366-L367)와 [Tenant API](https://github.com/MoDuTa/backend/blob/ffdf86abfd0df041ff51145f16f02991e24ccef5/docs/tenant/Tenant_API명세서.md#L2815-L2857)에 명시된 두 건이다. [등록 시 발행 코드](https://github.com/MoDuTa/backend/blob/ffdf86abfd0df041ff51145f16f02991e24ccef5/services/tenant/src/main/java/com/moduta/tenant/application/tenant/TenantEvents.java#L58-L61)에서도 `EV-TNT-06`의 `DEPLOY`, `schemaVersion=1`을 확인했다.
- **신규 6개 토픽**은 [백엔드 #259](https://github.com/MoDuTa/backend/issues/259)의 payload와 [#243](https://github.com/MoDuTa/backend/issues/243)의 발신·수신 방향을 따른다. **번호는 제안 단계**다. [백엔드 PR #260](https://github.com/MoDuTa/backend/pull/260)의 `EV-INF-02`도 시험값이다. 양 팀이 번호를 최종 대조하기 전에는 운영에 사용하지 않는다.
- **인프라 모의 검사**는 검토용 JSON의 확정 번호(`reference`)와 제안 번호(`proposal`) 중 정확히 하나만 사용한다. 두 집합 전체에서 중복을 검사하고 토픽의 발신자와 번호를 대조한다. 기존 시험용 `simulation:` 식별자를 제안 번호로 간주하거나 이전 기록을 자동 변환하지 않는다.
- [백엔드 #89](https://github.com/MoDuTa/backend/issues/89)에서 서비스별 Kafka 자격 증명 키와 토픽·그룹 권한표를 확정해야 한다. 내부 HTTP 발신자 `infra.central`의 토큰으로 Kafka에 인증하지 않는다. 운영 전용 사용자와 소비 그룹의 이름을 해당 주소에서 유추하지 않는다.

## 봉투와 예외 처리

[공통 규격 4장](https://github.com/MoDuTa/backend/blob/ffdf86abfd0df041ff51145f16f02991e24ccef5/docs/공통_API·DB규격.md#L93-L124)과 [이벤트 봉투](https://github.com/MoDuTa/backend/blob/ffdf86abfd0df041ff51145f16f02991e24ccef5/common/event/src/main/java/com/moduta/common/event/EventEnvelope.java)를 대조했다.

1. 봉투는 `eventId`, `eventType`, `schemaVersion`, `occurredAt`, `tenantId`, `payload`로 구성한다. `eventId`와 중단 결과의 `requestEventId`는 소문자 하이픈 표기의 UUIDv7이다. 메시지 키와 봉투 및 payload의 `tenantId`는 [지자체 번호 규칙](https://github.com/MoDuTa/backend/blob/ffdf86abfd0df041ff51145f16f02991e24ccef5/docs/tenant/Tenant_기능명세서.md#L246)에 따라 모두 같은 ASCII 숫자 세 자리 문자열(`001`~`999`)이어야 한다. `000`과 정수 `3`은 거부한다. 필드 확장은 단일 계약과 양측 처리를 함께 검토한다. 현재 모의 검사에서는 버전 1과 정의된 필드만 받는다.
2. `occurredAt`, `requestedAt`, `checkedAt`, `verifiedAt`, `invalidatedAt`, `recoveredAt`은 한국 시간대의 ISO 8601 형식이다. 예시는 `2026-12-28T14:00:00+09:00`이다. 오프라인 검사는 초 단위 또는 소수점 이하 1~6자리를 허용하며 시간대 누락·UTC·다른 오프셋을 거부한다. GitOps 내부의 Unix 시각·만료 계산과 Kubernetes 자체 시각은 유지한다.
3. [작업 원장](https://github.com/MoDuTa/backend/blob/ffdf86abfd0df041ff51145f16f02991e24ccef5/docs/tenant/Tenant_ERD.md#L233-L252)의 작업 ID 길이와 내부 API 경로에 맞춰 `jobId`는 영숫자·밑줄·하이픈 1~40자로 검사한다. `endAppliedNo`와 `verifyRound`는 양의 JSON 정수다. [Gateway 검사](../scripts/gitops/tenant_checks.py)에서 두 Pod의 각 7개 필드를 검사한다. 현장 증빙·담당자 확인과 철거 직전 재승인은 따로 대조한다.
4. 결과의 `failureReason` 필드는 항상 포함한다. `EV-INF-01` 완료 시 null, 실패 시 비어 있지 않은 사유가 필요하다. 중단 결과의 세부 규칙은 모의 기준으로 `CANCELLED`·`ALREADY_COMPLETED`는 null, `CANCEL_FAILED`는 사유 필수, `ALREADY_FAILED`는 이전 실패 사유 또는 null을 허용한다. 운영 전 백엔드와 확정한다.
5. 이벤트 번호 순으로 업무 순서를 판단하지 않는다. [상태 검사](../scripts/gitops/tenant_lifecycle.py)는 [중단 요청 대조 기준](https://github.com/MoDuTa/backend/issues/246)에 따라 `tenantId + jobId + requestEventId`를 비교한다. [리뷰](https://github.com/MoDuTa/infra/pull/26#discussion_r5070124278)를 반영한 모의 정책은 첫 응답이 `CANCEL_FAILED`였으면 배포가 나중에 완료돼도 동일 요청에는 첫 결과와 당시 확인 시각을 그대로 돌려준다. 확정된 배포 결과는 `EV-INF-01`로 별도 재전송하고, 새 중단 요청은 새 `eventId`로 판단한다. 최초 응답 보존 방식은 양 팀의 합의 대기 항목이다.
6. 철거 결과 재요청은 `TEARDOWN`에 한정한 일반 업무 이벤트다. 처리 중이면 기다리고 결과가 불명확하면 기록과 자원을 대조한다. 확정된 경우 기존 여섯 필드를 그대로 보낸다. 대기 시간은 실제 연동 측정 후 정한다.

## 운영 승인 전 확인

Tenant와 인프라의 자격을 분리하고 `SASL_SSL`과 SCRAM-SHA-512, 브로커 인증서·호스트를 확인한다. [기존 Kafka ACL](../terraform/modules/kafka/README.md#토픽과-컨슈머-그룹별-acl)에 따라 대상 토픽과 그룹별로 승인한다. 수신 측의 업무 토픽 쓰기, 발신 측의 업무 토픽 읽기, 전체 그룹이나 클러스터 생성 권한을 열지 않는다. 발행 서비스의 토픽 생성, 재시도·실패 토픽과 파생 그룹은 별도 목록이 있어야 심사할 수 있다. 새 소비자는 커밋된 오프셋이 없을 때만 `earliest`로 시작하고 파티션별 위치를 확인한다.

실패 토픽 전용 `kafka-replay`와 `DeadLetterReplayApplication`, 아웃박스용 `OutboxResendApplication`은 [별도 복구 절차](vault-compatibility.md#kafka)에만 사용한다. 운영 전에는 발신자별 허용·거부와 재전송, 장애 이후 이력 보존, 승인 유지와 중복 실행 방지를 실제 환경에서 검증해야 한다. 이 계약은 Kafka 연결이나 이벤트 발행·소비를 수행하지 않는다.
