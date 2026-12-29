# Tenant 작업 직전 조회와 Gateway 철거 증빙

2026년 12월 29일 협의 내용을 반영한 **오프라인 검사**다. [검사 코드](../scripts/gitops/tenant_checks.py)는
모의 응답과 렌더링한 GitOps 설정, 별도 관측 자료를 대조한다. 요청이 실패하거나 현재 근거를
확인할 수 없으면 철거를 보류한다. 실제 토큰 발급, API 연결, 철거 권한과 운영 승인은 비활성 상태다.

## 합의된 두 조회와 확인 대기 항목

| 호출 시점 | 허용 경로 | 실행에 필요한 판정 |
| --- | --- | --- |
| 배포 및 재시도 직전 | `GET /internal/tenant/tenants/{tenantId}/deployment-jobs/{jobId}/eligibility` | 요청한 지자체와 작업이 현재 대기 작업이고 실행 가능해야 한다. |
| 철거 직전 | `GET /internal/tenant/tenants/{tenantId}/teardown-jobs/{jobId}/approval` | 요청한 지자체·철거 작업을 Tenant가 승인하고 최신 검증 증빙과 차수가 모두 일치해야 한다. |

[백엔드 #243](https://github.com/MoDuTa/backend/issues/243)의 [내부 인증 규격](vault-infra.md)에 따라
`infra-ops`의 `infra-deployer`가 `tenant.central:8080`에 위 두 GET만 호출하는 계약이다.
`X-Internal-Service` 값은 `infra`이며 `X-Internal-Token`과 `X-Request-ID`를 사용하고 `X-Tenant-ID`는 생략한다.
[배포 유효성 합의](https://github.com/MoDuTa/backend/issues/245)와
[철거 승인 합의](https://github.com/MoDuTa/backend/issues/262#issuecomment-8170031058)를 기준으로
모의 전송에서는 메서드·경로와 응답을 대조한다. 실환경 인증과 권한은 별도 확인 대상이다.

| 조회 | HTTP 200의 `data` 필드 | 인프라 확인 |
| --- | --- | --- |
| 배포 유효성 | `tenantId`, `jobId`, `currentJobId`, `isExecutable`, `reasonCode`, `checkedAt` | 지자체와 두 작업 번호가 요청과 일치하고 `isExecutable=true` |
| 철거 승인 | `tenantId`, `jobId`, `isApproved`, `evidenceId`, `endAppliedNo`, `verifyRound`, `reasonCode`, `checkedAt` | 지자체·작업 일치, `isApproved=true`, 현재 유효 증빙과 종료 적용 번호·검증 차수 일치 |

- Tenant는 현재 작업이 `DEPLOY`·`WAITING`인지 판단하고 등록 취소·중단·운영 종료·철거 대상을 차단한다.
  `jobStatus`는 응답에 없다. 배포 불가 사유 `JOB_MISMATCH`, `JOB_NOT_WAITING`, `TENANT_ENDED`,
  `DEPLOYMENT_CANCELLED`를 받으면 실행하지 않는다. 미등록 사유도 허용하지 않는다.
- 두 응답 모두 실제 불리언 참과 `reasonCode=null`을 요구한다. 인증 거부(403 `TNT_CALLER_DENIED`),
  무응답·시간 초과·기타 오류, 필드 누락·추가·타입 오류와 불일치는 보류한다. 이전 성공을 재사용하지 않는다.
- 모의 API-TNT-34는 위 8개 필드를 유지한다. 승인 시 `verifyRound`는 `NEVER_DEPLOYED`에서만 명시적
  `null`이고 다른 네 유형에서는 양의 정수다. `verificationType`·`deploymentEvidenceId`·`observationId`는
  [별도 증빙](tenant-evidence.md)으로 대조한다. 미등록 지자체의 HTTP 404 `TNT_TENANT_NOT_FOUND`도 보류한다.
- 지자체 번호는 `001`부터 `999`까지 ASCII 숫자 세 자리 문자열이다. API와 Kafka 시각은 `2026-12-28T14:00:00+09:00` 형식이다.
  모의 전송 함수는 매 시도마다 새로 호출하며 `checkedAt`을 그 시도의 고정 시각과 비교한다.
  [작업 원장](../scripts/gitops/tenant_lifecycle.py)은 지자체별로 작업 종류·번호와 사용한 응답 시각을 기록한다.
  서버 간 시계 허용 오차는 시험 입력으로만 조정한다.
  GitOps 승인·관측 만료와 Kubernetes 시각 형식은 유지한다.

## 철거 미승인과 재조회

[백엔드 #262](https://github.com/MoDuTa/backend/issues/262)의 순서대로 Tenant가 첫 사유 한 개를 정한다.
인프라는 업무 상태를 추정하지 않는다. 모의 시험의 `first_denial`은 Tenant가 넘긴 복수 조건의 순서만 검증한다.

| 우선순위 | 미승인 사유 | 의미 |
| ---: | --- | --- |
| 1 | `JOB_MISMATCH` | 요청이 해당 지자체의 현재 철거 작업과 다르다. 이전 작업의 실행을 중단한다. |
| 2 | `JOB_NOT_WAITING` | 현재 철거 작업이 결과 대기 상태가 아니다. |
| 3 | `REAPPROVAL_REQUIRED` | 새로운 유효 증빙이 있으나 같은 작업에 대한 명시적 재승인이 없다. |
| 4 | `EVIDENCE_INVALIDATED` | 승인 근거가 무효화됐고 대신 쓸 유효 증빙이 없다. |
| 5 | `EVIDENCE_MISSING` | 철거 검증 증빙 자체가 없다. |
| 6 | `TEARDOWN_CONDITIONS_NOT_MET` | 그 밖의 철거 선행 조건이 충족되지 않았다. |

- 2~6은 실행을 보류하고 조건이 해소되면 GET을 다시 호출한다. 무효화 후에는 같은 `jobId`와
  `WAITING`을 유지한다. 새 검증이 끝나면 4순위에서 3순위로 바뀐다. Tenant가 새 증빙으로 같은
  작업을 재승인하고 나머지 조건도 모두 충족해야 진행한다. EV-TNT-06을 다시 만들지 않는다.
- HTTP 200에 `isApproved=false`이면 **여섯 사유 모두** `evidenceId`, `endAppliedNo`, `verifyRound`
  세 키가 있고 값이 모두 `null`이어야 한다. 요청한 `tenantId`와 `jobId`, 사유 한 개, 이번 조회의
  `checkedAt`을 확인한다. 미등록 사유·누락·형식 오류와 식별자 불일치는 실행을 막고 원인을 확인한다.
  403 `TNT_CALLER_DENIED`는 인증 설정을 복구한 뒤 재조회한다.
- **두 GET 모두 요청당 응답 제한 시간 3초, 같은 요청의 자동 재시도 0회**다.
  5xx·통신 오류·시간 초과 시 실행을 보류한다. 3초를 넘긴 성공 응답도 폐기한다.
  이후 별도 요청에서 배포 중단·철거 차단·무효화 및 잠금 상태부터 다시 확인하고 새로 조회한다.
  이미 사용한 응답과 더 오래된 승인을 재사용하지 않는다. 철거 자체도 자동으로 반복하지 않는다.
- 오프라인 검사는 `LookupPolicy`의 단조 시계로 응답 시간을 재며 실제로 대기하지 않는다.
  이 모의 검사는 호출이 반환된 시점에 지연을 판정한다. 실연동에서는 전송 계층에도 같은 제한을 둔다.
  별도 재조회 간격과 최대 횟수, 서버 사이 시계 오차 허용치와 철거 결과 재요청 대기 시간은
  통합 시험 후 정한다. [Kafka 재시도와 EV-TNT-08](tenant-topics.md)은 각각 독립 절차다.

## 실행과 재시도

1. 배포 직전과 재시도마다 인프라의 작업별 중단·지자체 전체 철거 기록, 기존 GitOps 잠금과
   승인 SHA, 지역 7개 서비스의 준비 상태, 승인 이미지·발행 증빙과 실패 이력을 확인한다.
2. 새 조회 중 중단 또는 철거가 접수되면 실행을 보류한다. 조회 직후 승인 원본과 현재 작업을 대조하고
   Git 쓰기·병합·동기화·Secret 공급 시점에도 작업 세대와 잠금, 만료와 승인 상태를 다시 확인한다.
3. 이미 처리한 중단 요청과 확정된 배포 결과의 재전송은 [중단과 복구 기록](deployment-decision.md#12월-28일-합의의-모의-검증-범위)을 따른다.
   실제 쓰기와 원장 갱신의 직렬화, 재시작 시 최신 원장 확인은 운영 전 검증이 필요하다.

## 철거 유형과 중앙 Rental의 독립 검증

[기존 네 유형](https://github.com/MoDuTa/backend/issues/375#issuecomment-8174663921)에
[기간 경과 유형 제안](https://github.com/MoDuTa/backend/issues/375#issuecomment-8175511566)을 더해
로컬에서는 다섯 유형 중 하나를 Gateway 검증 전에 선택한다. [인수 기록 검사](../scripts/gitops/tenant_handover.py)는
지역 설정 승인 원본과 Tenant의 별도 대조 결과가 일치하는지 확인한다. 아래의 중앙 상세 응답은
두 Pod에서 각각 중앙 Rental이 처리한 기록이 있어야 유효하다. 404·409만으로 유형을 정하지 않는다.

| `verificationType` | 지역 Rental과 원본·인수 건수 | 성공한 조회의 `checkedCount` (시민 / 지자체 관리자 / 중앙 관리자) | `verifyRound` | `deploymentEvidenceId` | 중앙 상세 상태와 코드 |
| --- | --- | --- | --- | --- | --- |
| `WITH_HISTORY` | 배포됨, 양쪽 1건 이상, 조회 가능한 시민 이력 있음 | 각각 1 이상 | 실제 차수 | `null` | 200, `null` |
| `ZERO_HISTORY` | 배포됨, 양쪽 0건 | 0 / 0 / 0 | 실제 차수 | `null` | 404, `RNT_RIDE_NOT_FOUND` |
| `WITHDRAWN_ONLY` | 배포됨, 양쪽 1건 이상, 검증 시 모두 탈퇴 회원 이력 | 0 / 1 이상 / 1 이상 | 실제 차수 | `null` | 404, `RNT_RIDE_NOT_FOUND` |
| `EXPIRED_ONLY` (로컬 모의) | 배포됨, 양쪽 1건 이상, 회원 연결이 남았으나 모두 1년 경과 | 내부 인수 검증에서 각각 1 이상 | 실제 차수 | `null` | 404, `RNT_RIDE_NOT_FOUND` |
| `NEVER_DEPLOYED` | 등록 취소 확정과 지역 Rental 미배포 입증 | 인수 검증 미실시 | 명시적 `null` | 필수 | 409, `RNT_DETAIL_NOT_SWITCHED` |

[백엔드 #419](https://github.com/MoDuTa/backend/issues/419)의
`GET /internal/rental-history/handovers/{prevTenantId}` 호출 주체는 **Tenant**다. 로컬에서는
응답에 해당하는 `handover`와 배포 이력 `deployment`를 따로 준비한다. 인프라의 Rental 직접 조회 권한은 없다.

- 지역 Rental이 배포된 네 유형 모두 `prevTenantId`와 대상 번호, 양의 정수 `endAppliedNo`와
  `verifyRound`를 대조한다. API-RNT-53에서 `isPassed=true`, `sourceCount=receivedCount`,
  `missingCount=mismatchCount=0`이고 API-RNT-54에서 `isSwitched=true`여야 한다.
  `invalidatedAt=null`과 인수 검증 `verifiedAt` ≤ `switchedAt` ≤ 지역 설정 승인 시각을 확인한다.
  가장 큰 차수가 반환돼도 전환 전이거나 무효화된 차수는 거부한다.
- `queryResults`의 `citizen`·`tenantAdmin`·`centralAdmin`이 모두 `isSuccess=true`여야 한다.
  `ZERO_HISTORY`도 중앙 Rental이 관리자 두 권한의 빈 목록과 세 권한의 미존재 상세 응답을 실제로 확인해야 한다.
  조회 실패·미수행은 0건으로 세지 않는다. [#419의 건수 해석](https://github.com/MoDuTa/backend/issues/419#issuecomment-8174665789)에
  따라 `checkedCount`는 **인수 검증 당시 실제 확인한 건수**다. 0과 1 이상을 구분하며 현재 회원 연결 상태는 별도 확인한다.
- [Tenant가 Gateway 검증·재검증 전과 철거 승인 직전에 조회](https://github.com/MoDuTa/backend/issues/419#issuecomment-8175522562)하는
  두 값은 **요청 시점**의 상태다. 두 값만으로 조회 전환을 인정하지 않는다. API-TNT-34와 EV-INF-04의 필드도 그대로 둔다.

| `hasLinkedRides` | `hasViewableRides` | 현재 판정 |
| --- | --- | --- |
| 참 | 참 | 시민이 볼 수 있는 이력이 남아 있다. `WITH_HISTORY`에서 해당 시민의 본인 상세를 별도로 확인한다. |
| 참 | 거짓 | `EXPIRED_ONLY` 후보. [인수 검증의 내부 시민 조회](https://github.com/MoDuTa/backend/issues/364#issuecomment-8175523632)에는 1년 표시 제한을 적용하지 않으므로 과거 조회 건수는 양수일 수 있다. |
| 거짓 | 거짓 | 원본이 0건이면 `ZERO_HISTORY`다. 원본이 있으면 전체 탈퇴와 유형에 맞는 인수 검증을 독립 확인해야 `WITHDRAWN_ONLY`로 인정한다. |
| 거짓 | 참 | 회원과 연결되지 않은 이력이 시민에게 보이는 모순이므로 거절한다. |
| 누락·`null`·타입 오류 | 어느 한쪽이라도 해당 | 거짓으로 해석하지 않는다. 기록이 없을 때의 미배포 예외는 별도 증빙을 요구한다. |

검증 기록이 없으면 HTTP 200에도 요청한 `prevTenantId`, `isSwitched=false` 외에
`queryResults`와 현재 상태 두 값을 포함한 나머지 필드가 모두 `null`이다. 이 응답만으로 0건 검증 통과나 미배포를 인정하지 않는다.

`NEVER_DEPLOYED`는 기록 없음과 함께 [등록 취소](https://github.com/MoDuTa/backend/issues/276)와
`deploymentEvidenceId`에 연결된 완전한 독립 조사 기록을 요구한다. 모의 입력에서 관련 작업은 중복 없이
모두 `CANCELLED`여야 한다. GitOps·Argo CD 동기화, Deployment·ReplicaSet·Pod·Service, 스키마·마이그레이션,
실행, 잔존 자원, 데이터, EV-RNT-13 이력은 **각각 조회를 마치고 비어 있어야 한다**.
부분 생성·실패, 모순되는 회신, 자료 누락이나 확인 불가는 철거를 보류하고 담당자가 별도 정리 조건을 확인한다.
API-RNT-52~54 수행 기록을 만들지 않으며 두 Gateway에서 해당 번호의 `BLOCKED`를 유지한다.

## Gateway 확인 순서

확인한 [Gateway 설정](https://github.com/MoDuTa/backend/blob/2babd59047172a57e1250606fdd91a1f14bf77e0/gateway/src/main/resources/application.yaml#L6)은
`classpath:routes.yaml`을 가져온다. [백엔드 #152에서 합의한](https://github.com/MoDuTa/backend/issues/152#issuecomment-8170031497)
`/etc/moduta/routes/routes.yaml` 마운트만으로 프로세스가
설정을 읽었다고 판단하지 않는다. 실제 파일 로딩과 적용 버전을 확인하기 전에는 운영 철거를 보류한다.

1. 지역 처리가 필요한 동안 `ACTIVE`를 유지한다. 보존·이관·마감 대조·정리를 마치고 위 유형별
   인수 검증과 조회 전환을 확인한다. 미배포 예외만 등록 취소와 미배포 확인으로 대체한다.
2. [배포 절차](../argocd/README.md)에 따라 대상만 `BLOCKED`로 바꾸고 Gateway 두 대를 순차 교체한다.
   [배포 판정](../scripts/gitops/release.py)의 `judge`로 승인·이력·잠금·이미지·ReplicaSet·응답 주체를
   다시 검사한다. 두 Pod 모두 준비되고 별도 관측한 적용 버전이 렌더링한 Deployment의 `gateway-routes-…`
   ConfigMap 이름과 일치해야 한다. 차단 도중 한쪽이 실패하면 중단한다. 롤백에서 직전 정상 Pod를
   유지하는 조건은 [Gateway 복구 절차](gateway-regions.md)를 따른다.
3. 격리 시험의 예로 서울 `001`을 차단하고 대전 `002`를 `ACTIVE`로 유지한다. 두 Pod 각각에서
   서울 지역 상세 RT-GWY-06의 410 및 하위 전달 0건, 서울 중앙 상세 RT-GWY-14의 유형별 처리 결과,
   대전 지역 상세 RT-GWY-06의 200과 실제 지역 Rental 처리·데이터 혼입 없음을 확인한다.
   410 뒤 중앙 상세는 클라이언트가 별도로 요청한다. Gateway가 자동 재전송하거나 리다이렉트하지 않는다.
4. [검증 Job의 JSON과 독립 자료](tenant-evidence.md)를 대조한다. 두 Pod의 여섯 요청 검증 후
   담당자가 최종 확인한 시각을 EV-INF-04의 `verifiedAt`으로 기록한다. 이때부터 `infra-deployer`가
   발행 조건을 충족한다. 인수 검증 시각과 Gateway 최종 확인 시각은 구분한다.
5. Tenant가 조건과 중복 여부를 확인하고 발급한 철거 작업의 EV-TNT-06을 처리한다. 삭제 직전에는
   진행 중인 쓰기와 대기 중인 병합이 없도록 하고 Git·Argo CD·Secret 변경을 막는다. 새 API-TNT-34
   조회 전후로 잠금·작업 세대·현재 증빙·Pod·설정·유효 기간과 최신 조회 가능 상태를 다시 확인한다.
   모의 잠금 자료 `currentBasis`는 해당 증빙·관측·배포 근거·이력 참조와 이번 확인 시각을 연결한다.
6. 승인 조회 성공만으로 `REMOVED`를 확정하지 않는다. [회수 절차](vault-rotation.md)와 철거 완료를 확인한 뒤
   기존 번호를 `REMOVED`로 남겨 지역 차단과 중앙 이력 조회를 유지한다. 실제 동시성 제어, 분산 잠금,
   영구 보관과 응답 출처 확인은 운영 승인 후 시험한다.

## 시민 탈퇴 이후 보류와 원복

[#261의 무효화 합의](https://github.com/MoDuTa/backend/issues/261#issuecomment-8175111352)와
[#262의 승인 보류 합의](https://github.com/MoDuTa/backend/issues/262#issuecomment-8175112499)에 따라
**먼저 변화를 확인한 쪽이 즉시 철거를 막는다.** Tenant는 EV-INF-05 수신 전에도 승인을 보류한다.
인프라는 기존 승인이 있어도 삭제를 차단하고 대상 증빙을 무효화한 뒤 `HISTORY_ACCESS_CHANGED`로
EV-INF-05를 통지한다. `WITH_HISTORY`에서 예상 밖의 404가 나와도 우선 보류하고 유형을 바꾸지 않는다.

[재검증 합의](https://github.com/MoDuTa/backend/issues/375#issuecomment-8175110215)와 기간 경과 제안을
[로컬 검사](../scripts/gitops/tenant_access.py)에서 다음과 같이 구분한다. `OTHER_LINKED`와
`ALL_WITHDRAWN`은 기존 증빙을 무효화한 뒤 별도로 확인한 상태를 나타내는 **모의 입력**이다.
API·이벤트 필드나 새 검증 유형으로 전송하지 않는다.

- `OTHER_LINKED`이면 다른 시민의 정상 조회 가능한 이력과 기존 인수·전환 기록의 유효성을 확인한다.
  `WITH_HISTORY`·`BLOCKED`·같은 `verifyRound`를 유지하고 다른 시민의 이력으로 두 Pod를 다시 검사한다.
  같은 차수의 인수 기록 지문과 새 이력 참조를 대조한다.
- `EXPIRED_ONLY`이면 [기간 경과만으로 차수·전환을 무효화하지 않는다](https://github.com/MoDuTa/backend/issues/261#issuecomment-8175537296).
  최초 `WITH_HISTORY` 배포 승인과 중앙 200 관측 원본은 보존한다. 요청 시점의 조회 가능 여부만 달라져야 하며
  당시 인수 건수와 권한별 조회 결과를 다시 쓰지 않는다. 설정 변경이나 Pod 교체 없이도 새 검증이 가능하다.
  두 Pod에서 기존 차수로 중앙 Rental이 처리한 404와 지역 410·전달 0건, 대전 정상 응답과 혼입 없음을 다시 확인한다.
  `HISTORY_ACCESS_CHANGED`로 이전 Gateway 증빙만 무효화하고 새 `evidenceId`를 발급하는 흐름을 모의 시험한다.
- `ALL_WITHDRAWN`이면 전체 탈퇴를 독립 확인하고 [승인된 중앙 Gateway 복구 절차](gateway-regions.md)에 따라 먼저 `ACTIVE`를 복구한다.
  기존 두 Pod가 교체되고 새 두 Pod에서 각각 **지역 Rental이 처리한** 404 `RNT_RIDE_NOT_FOUND`와
  승인된 복구 결과를 확인한다. 그 뒤에만 Rental의 기존 차수 무효화와 `isSwitched=false`를 확인한다.
  더 높은 새 차수로 인수 검증과 전환을 마친 뒤 `WITHDRAWN_ONLY`를 다시 판정하고 `BLOCKED`를
  재배포해 두 Pod를 모두 검사한다. 한쪽이라도 지역 전달이 불명확하면 중앙 전환을 유지하고 보류한다.

시민 A의 증빙을 무효화한 뒤 B를 골랐는데 B도 탈퇴하거나 조회 기간이 지나면
**복구 시작 전이고 새 증빙을 확정하기 전**에만 같은 원본을 기준으로 재판정한다.
현재 대기 중인 `jobId`, 지자체, 종료 적용 번호, 검증 차수와 원본 증빙 번호를 고정한다.
직전 판단보다 늦은 독립 대조 결과를 받아 C 선택·전체 탈퇴·기간 경과를 구분한다.
이전 판단과 사유를 시간 순서대로 남기고 재시작 후에도 중복·역순 결과, 이전 시민 참조 재사용을 거부한다.

세 경우 모두 같은 종료 적용 번호에서 새 관측·실행·요청·증빙 번호와 담당자 확인이 필요하다.
기존 `WAITING` 작업은 무효화 통지의 전달 확인과 Tenant의 명시적 재승인 후 삭제 직전 API-TNT-34를
다시 조회한다. 실패가 확정된 작업의 복구는 [백엔드 #384](https://github.com/MoDuTa/backend/issues/384)에서 별도로 다룬다.

[Rental의 원복 기준 회신](https://github.com/MoDuTa/backend/issues/375#issuecomment-8175113693)에 따라
`ZERO_HISTORY`와 `WITHDRAWN_ONLY`는 두 Pod 각각의 지역 Rental 처리 기록과 예상 404를 함께 확인한다.
기간이 지난 이력만 남았을 때도 원본 변경 등 별도 사유로 원복한다면 같은 지역 404 확인이 필요하다.
미배포 예외는 지역 경로를 복구하거나 기존 차수를 무효화하는 절차가 없다.
[백엔드 PR #432](https://github.com/MoDuTa/backend/pull/432)의 인수 검증·미배포 409 기준과 [#433](https://github.com/MoDuTa/backend/pull/433)의 1년 표시 기준이 develop에 반영됐다. #419의 두 현재 상태 필드와 신규 Tenant 조회는 연동 이전까지 모의 시험에 한정한다.
정상 이력의 지역 원복은 두 Pod에서 지역 처리 200을 요구한다.

## 삭제 직전 최신성 확인 제안

[백엔드 #262](https://github.com/MoDuTa/backend/issues/262#issuecomment-8175538369)의 삭제 직전 승인 재조회는 유지한다.
시민 상세의 1년 경과만으로는 별도 이벤트가 발생하지 않는다. Tenant가 최신 상태를 확인하거나 전달할 수 없으면 철거를 보류한다.

- [Rental이 권고한 B안](https://github.com/MoDuTa/backend/issues/375#issuecomment-8176049458)에서는 Tenant가
  승인·재승인 직전 #419 결과와 확인 시각을 따로 저장한다. 내부 GET은 저장한 자료의 차수·유효성·최신성을 검사한다.
  GET 처리 도중 Rental을 다시 호출하면 공통 단일 호출 규칙에 어긋날 수 있다.
- `GET /internal/tenant/tenants/{tenantId}/gateway-verification` 추가는 **공통 명세 승인 대기**다.
  [모의 대조 함수](../scripts/gitops/tenant_handover.py) `check_stored_verification`은 저장한 근거와 시각,
  시험자가 명시한 최신성 조건을 검사한다. 기존 API-TNT-34의 여덟 필드나 네트워크 권한에 추가하지 않았다.
- 한국 날짜 기준 당일·최근 10분 이내 조건, 오래된 기록의 별도 미승인 사유, 응답 후 별도 갱신,
  재조회 간격·횟수와 신규 접근 권한은 제안 단계다. 운영 기본값에 넣지 않는다.
  공통 규격 3.2와 설계 문서 10.1에 대한 백엔드 담당자 4인 확인과 실제 연동 검증이 필요하다.
- 특정 시민의 같은 이용 내역은 [API-RNT-25 재확인 제안](tenant-evidence.md#검증용-시민-계정과-세션)에 따라 모의 검사한다.
  [회귀 시험](../scripts/gitops/test_tenant_access.py)은 여러 차례의 탈퇴·기간 경과와 최종 대조 자료의 시각 변경을 포함한다.

## 관측과 잠금 상실이 겹칠 때

승인 GET 응답 후 최종 쓰기 잠금의 `currentBasis.checkedAt`을 응답 시각으로 다시 대조한다.
예를 들어 시험 입력에서 허용 오차가 1초이고 14:00:01에 시작해 14:00:02의 응답을 받았다면
14:00:02의 최신 근거가 필요하다. 최초 시각의 근거만 남았거나 시계가 역행하거나 허용 범위를 벗어나면 보류한다.
시각을 갱신해도 지자체·작업 번호·종료 건·차수·증빙·관측 번호, 최초 승인 지문, 잠금 소유권과 작업 세대는 고정한다.

[PR #30 리뷰](https://github.com/MoDuTa/infra/pull/30#discussion_r5070504725)에 따라 관측 직전의
증빙 번호와 지문을 고정한다. 최종 관측이 달라지면 잠금 재확인보다 먼저 그 번호를 무효화한다.
최초 기록과 시각을 유지하고, 현재 증빙이 그 번호일 때만 활성 표시를 지우고 작업 세대를 한 번 올린다.
다른 관측자가 이미 발급한 새 증빙은 보존한다. 잠금을 잃은 작업은 삭제하거나 새 승인을 만들 수 없다.

관측값이 같으면 최종 잠금·세대·작업·증빙 상태를 재검사한다. 잠금만 잃으면 유효 증빙은 유지하며
새 승인 GET 없이 재개할 수 없다. 렌더링과 증빙 검사를 먼저 마치고 마지막 잠금 뒤에는 외부 재조회 없이
고정한 자료와 관측값의 지문을 다시 비교한 뒤에만 실행 상태로 전환한다.

예정된 변경은 사전 무효화하고 예상 밖 변경은 발견 즉시 차단한다. 최초 관측에서 원인이 미상이라면
이유를 추정하지 않고 통지 대기 상태를 남긴다. `infra-deployer`가 EV-INF-05 원본을 기록하고
전달을 확인할 때까지 철거를 보류한다. 통지 실패·확인 불가와 상태 관측 실패도 보류한다.
재시작·재전송 뒤에도 무효화는 유지한다. 재검증에 성공해도 이전 통지의 전달 확인과 새 증빙에 대한
Tenant 재승인이 별도로 필요하다. 운영 원장과 발행의 원자성 및 복구 방식은 실제 연동 전에 검증한다.

## 검증 완료 이벤트와 내부 증빙의 구분

[이벤트 규격](tenant-topics.md)에 따라 EV-INF-04의 `payload`는 `tenantId`, `endAppliedNo`, `verifyRound`,
`verificationType`, `observationId`, `deploymentEvidenceId`, `evidenceId`, `gatewayResults`, `verifiedAt`을 담는다.
로컬 검사에서는 사용하지 않는 `deploymentEvidenceId`도 명시적 `null`로 받는다. 키 누락과 `null`을
구분하며 기존 일곱 필드 결과에 누락된 값을 추정해서 채우지 않는다. `gatewayResults`는 서로 다른 두 Pod에서
각각 다음 아홉 필드를 요구한다.

| 필드 | 타입 | 성공 조건 |
| --- | --- | --- |
| `podUid` | 문자열 | 실제 관측한 두 Pod UID와 일치 |
| `configVersion` | 문자열 | 양쪽 모두 승인된 적용 버전과 일치 |
| `regionalDetailStatus` | 정수 | 410 |
| `regionalForwardCount` | 정수 | 0 |
| `centralRouteVerified` | 불리언 | 중앙 Rental 처리 기록과 대조한 `true` |
| `centralDetailStatus` | 정수 | 유형별 200·404·409 |
| `centralResponseCode` | 문자열 또는 `null` | 유형별 `null`·`RNT_RIDE_NOT_FOUND`·`RNT_DETAIL_NOT_SWITCHED` |
| `otherTenantsPassed` | 불리언 | 다른 활성 지역 Rental의 실제 처리 200과 혼입 없음을 대조한 `true` |
| `checkedAt` | 문자열 | 한국 시각 ISO 8601, 담당자 확인 시각 이하 |

두 Pod의 여섯 요청 원본과 인프라 담당자 확인은 [증빙 보관안](tenant-evidence.md)에 따라 모의 검증한다.
무효화 이후 새 증빙은 기존 요청·관측·실행 번호를 재사용할 수 없다. 무효화 이전의 검사도 재승인 근거로 쓰지 않는다.
[회귀 시험](../scripts/gitops/test_tenant_checks.py)은 기존 GitOps 모의 배포와 독립 관측을 사용한다.
설정·Pod 불일치, 지역 전달 발생, 중앙 처리 주체 오류와 담당자 확인 누락은 정상 상태 코드가 있어도 거부한다.
