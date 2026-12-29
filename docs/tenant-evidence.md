# Gateway 검증 결과 전달과 철거 증빙 보관

2026년 12월 29일 기준 [백엔드 #259](https://github.com/MoDuTa/backend/issues/259)와
[#261](https://github.com/MoDuTa/backend/issues/261)의 역할 분리 및 작업별 JSON 전달을 모의 검증한다.
인프라는 `evidenceId`별 검증 원본, 최종 확인자·시각과 무효화 이력을 관리한다.
Tenant는 [#262](https://github.com/MoDuTa/backend/issues/262)에 따라 자체 철거 조건을 확인하고
철거 `jobId`와 증빙을 연결해 승인·무효화·재승인 이력을 관리한다. Tenant는 Kubernetes API나 원본 S3에
직접 접근하지 않는다. 실제 관측 수집기와 운영 전달 경로는 연결하지 않았다.

## 작업별 전달 절차

[백엔드 #243](https://github.com/MoDuTa/backend/issues/243)에 따라 `infra-ops`에서 별도 ServiceAccount를
사용하고 `app.kubernetes.io/name` 라벨 값을 각 이름과 같게 둔다. [NetworkPolicy](vault-infra.md)는
같은 송신 주체 조건에서 네임스페이스와 라벨을 함께 확인한다. 운영 권한과 실제 적용은 비활성 상태다.

| ServiceAccount 및 라벨 값 | 허용하는 송신 | 역할 |
| --- | --- | --- |
| `infra-gateway-verifier` | `central`의 Gateway Pod 두 대 각각 TCP 8080, DNS UDP/TCP 53 | 요청을 실행하고 작업별 JSON 기록. Kafka 권한 및 발행 이벤트 없음 |
| `infra-deployer` | `tenant.central:8080` TCP, Kafka TCP 9092, DNS UDP/TCP 53 | 승인·증빙 대조, EV-INF-04·05 발행 판단 및 Tenant 조회 |

Pod 조회·수집·전달은 다음 **인프라 설계안**을 합성 입력으로 검사한다.

1. 승인된 GitOps 관측 주체가 최소 권한으로 `central`의 두 Gateway Pod UID·주소와 실제 적용 버전을
   확인한다. 검증 실행 번호와 대상 정보를 해당 작업에만 읽기 전용으로 전달한다.
2. `infra-ops`의 `infra-gateway-verifier` Job은 두 Pod를 개별 주소로 직접 확인한다.
   Service 호출만 반복하면 같은 Pod에 도달할 수 있다. 결과는 작업별 JSON으로 남긴다.
   이 시점에 철거 `jobId`는 없어도 된다. Job은 Tenant API·Kafka·RDS·Redis에 접근하지 않는다.
3. 별도 수집 주체가 실행 주체·종료 코드 0·대상과 여섯 요청의 독립 추적 기록을 대조한다.
   인프라 담당자가 원본을 최종 확인하면 승인된 결과와 별도 확인 기록을 읽기 전용으로 전달한다.
4. `infra-deployer`가 실행 번호별 결과를 승인 원본 및 최신 GitOps 관측과 대조한 뒤에만
   EV-INF-04를 발행한다. 두 실행 주체 모두 Pod 조회용 Kubernetes API나 S3 직접 권한이 없다.
   Git 반영과 Argo CD 동기화는 별도 GitOps 실행 주체가 맡는다.

## 검증용 시민 계정과 세션

승인 후 [Account 담당자](https://github.com/MoDuTa/backend/issues/307)가 검증용 시민 계정을 준비하고
[Rental 담당자](https://github.com/MoDuTa/backend/issues/305)가 검증 대상과 다른 활성 지역의 조회 자료를 준비한다.
인프라 담당자는 승인된 로그인 절차로 유효한 `CITIZEN` 일반 세션의 단기 Access Token만
해당 검증 Job에 전달한다. 비밀번호·Refresh Token·인프라 내부 호출 토큰은 전달하지 않는다.
두 Pod의 여섯 요청은 한 시민의 한 세션에서 실행한다. Pod별 별도 로그인, 401·403, 세션 만료,
인증정보 누락, 시민 또는 이용 내역 불일치는 검증 실패로 처리하고 EV-INF-04 발행과 철거를 보류한다.

[오프라인 검사](../scripts/gitops/tenant_evidence.py)는 로그인이나 API 호출 없이 합성 결과만 대조한다.
별도로 수집한 `accessCheck`에서 실행 번호·여섯 요청 번호·대조용 참조, 인증과 세션 유지 여부를 확인한다.

- 두 Pod의 대상 지역·중앙 상세 네 건은 같은 `historyRef`를 사용한다. `WITH_HISTORY`에서만
  `existingTarget=true`로 두고 같은 시민의 같은 이용 내역을 대조한다. 나머지 유형은 해당 지역 형식의
  미존재 대여 번호를 가정해 [유형별 응답](tenant-checks.md#철거-유형과-중앙-rental의-독립-검증)을 검사한다.
- 다른 활성 지역의 상세 두 건은 별도의 정상 이력 하나와 연결된 `otherHistoryRef`를 쓴다.
  두 참조는 서로 다른 소문자 16진수 64자리 합성값이다. 실제 발급·폐기 방식은 별도로 정한다.
- 인증정보·세션 식별자·개인정보는 로그나 JSON에 저장하지 않는다.
  검증 Job 결과, 이벤트, 원장과 보관 원본에는 `accessCheck`도 포함하지 않는다.

### 철거 대기 중 같은 시민의 재확인

[Rental의 의견](https://github.com/MoDuTa/backend/issues/375#issuecomment-8176049458)에 따라
`WITH_HISTORY`의 최초 검증 시민이 같은 건을 여전히 조회할 수 있는지 모의 검사한다.
[API-RNT-25](https://github.com/MoDuTa/backend/blob/2babd59047172a57e1250606fdd91a1f14bf77e0/docs/rental/Rent_API명세서.md#L1584-L1604)는
시민 본인의 중앙 상세 조회다. 이전 지자체 번호와 동일한 이력을 대조하며 인프라의 Rental 직접 호출은 열지 않는다.
[검사 코드](../scripts/gitops/tenant_access.py)는 합성 참조와 동일 시민 여부 및 마스킹한 판정 자료만 받는다.
실제 회원·대여 번호, 인증정보, 원본 요청·응답은 Git·증빙 JSON·검증 결과·로그에 남기지 않는다.

| 재확인 결과 | 철거 판단 |
| --- | --- |
| 200과 중앙 Rental 실제 처리 | 기존 증빙을 유지할 수 있다. 삭제 직전 최신 승인과 쓰기 잠금은 별도로 확인한다. |
| 404 `RNT_RIDE_NOT_FOUND` | 기존 증빙을 `HISTORY_ACCESS_CHANGED`로 무효화하고 철거를 보류한다. [현재 상태와 인수 기록](tenant-checks.md#철거-유형과-중앙-rental의-독립-검증)을 다시 대조한다. |
| 409 `RNT_DETAIL_NOT_SWITCHED` | 철거를 보류하고 전환 기록을 확인한다. 이 응답만으로 시민 탈퇴나 기간 경과를 판정하지 않는다. |
| 인증 실패 | 세션 만료와 탈퇴를 구분할 때까지 보류한다. 정상 재인증 후 새로 확인하거나 담당자가 조회 불가를 확인한 뒤 무효화한다. |
| 5xx·시간 초과 | 보류 상태를 유지하고 추후 별도로 재확인한다. 자동 재시도 주기와 횟수를 임의로 정하지 않는다. |

대체 시민도 탈퇴한 경우 기존 증빙의 무효화를 유지한다. [재판정 이력](tenant-checks.md#시민-탈퇴-이후-보류와-원복)과
새 증빙을 분리해 보관한다. 기간 경과만으로 기존 Rental 검증 차수를 무효화하지 않는다.
중앙 상세 404는 두 Pod 각각의 실제 처리 기록, 유효한 차수와 전환, 회원 연결 및 두 관리자 권한의
이력 조회 성공을 함께 확인해야 `EXPIRED_ONLY`의 모의 증빙으로 쓸 수 있다.

## 작업별 JSON과 별도 확인 기록

| 구분 | 합성 자료의 필드와 검사 |
| --- | --- |
| 작업별 JSON | `executionId`, `tenantId`, `endAppliedNo`, `verifyRound`, `verificationType`, `observationId`, `deploymentEvidenceId`, `evidenceId`, `pods`만 허용한다. 모의 실행 번호는 소문자 16진수 64자리다. |
| Pod별 결과 2건 | `podUid`, `configVersion`, `address`, `port`, `checkedAt`, `captureComplete`, `otherTenantsPassed`, `regional`, `central`, `other`를 대조한다. |
| 각 요청 | `requestId`, `historyRef`, `checkedAt`, `route`, `tenantId`, `status`, `servedBy`를 확인한다. 대상 지역은 `forwards=[]`, 중앙·다른 지역은 `forwarded=true`와 `code`를 확인한다. |
| 별도 확인 기록 | `evidenceId`, 확인자 `reviewer`와 `confirmedAt`, `confirmed=true`, 이벤트 본문·배포 결과·추적·관측·인수 대조 자료의 지문을 보관한다. `resultPin`은 실행 번호·JSON·확인 기록을 함께 묶은 지문이다. |

누락·잘림·중복 키·변조·다른 실행 자료 혼입을 거부한다. 재시작 후에도 과거 실행·관측·요청 번호를
새 증빙에 재사용할 수 없다. 검증 결과만 있고 승인 원본이나 실제 상태를 대조할 수 없으면
검증 완료와 철거를 보류한다.

## 검증 원본의 범위

`observationId`는 배포 승인과 별도로 확인한 Pod 목록에 연결하고 `executionId`는 이번 검증 Job과 연결한다.
`evidenceId`는 이 자료와 담당자 확인을 묶는 번호다. [원본 검사](../scripts/gitops/tenant_checks.py)는
EV-INF-04에서 관측값을 역산하지 않고 다음 자료를 비교한다.

- `routeApprovals`의 승인 근거와 `gatewayReviews`의 Tenant 대조 자료 `comparison`을 확인한다.
  인수 검증 응답과 배포 이력은 [유형별 조건](tenant-checks.md#철거-유형과-중앙-rental의-독립-검증)에 따라 따로 검사한다.
- 독립 `observation`의 대상 번호·관측 번호·실행 번호·Git SHA·적용 버전과 현재 GitOps 배포 기록을 맞춘다.
  `targets`에 준비된 두 Pod의 서로 다른 UID와 서로 다른 IP 주소, 포트 8080, 각각의 적용 버전이 필요하다.
  Service 응답 반복, 중복 대상, 교체된 Pod의 과거 기록이나 승인되지 않은 설정은 거부한다.
- `traces`에는 Pod별로 아래 세 요청을 남긴다. 여섯 `requestId`가 모두 달라야 한다.
  중앙과 타 지역의 독립 `processing` 기록은 요청 번호·지자체·처리 서비스·Gateway Pod UID·상태·코드와
  `tenantDataMixed=false`를 확인한다. Job의 `forwarded=true`나 Gateway 자체 오류만으로 처리를 인정하지 않는다.

| Pod별 요청 예시 | 기대하는 응답과 근거 |
| --- | --- |
| 서울 `001` 지역 상세 RT-GWY-06 | 410, `servedBy=null`, `captureComplete=true`이고 지역 전달 목록이 비어 있음 |
| 서울 `001` 중앙 상세 RT-GWY-14 | 별도 요청, `http://rental.central:8080`에서 처리한 유형별 200·404·409와 해당 코드 |
| 대전 `002` 지역 상세 RT-GWY-06 | `http://rental.region-002:8080`에서 처리한 200, `code=null`, 지역 간 혼입 없음 |

- 승인 시각 ≤ 독립 관측 시각 ≤ 각 요청 시각 ≤ 해당 Pod 확인 시각 ≤ 담당자의 `confirmedAt` =
  EV-INF-04의 `verifiedAt` ≤ 대조 시각을 요구한다. 관측의 `expiresAt`에 도달하면 거부한다.
  내부 기록은 [이벤트](tenant-topics.md)의 아홉 Gateway 결과 필드에 추가하지 않는다.
- 보관용 원본에는 승인된 항목만 담는다. 확인자는 감사용 식별자로 추적한다.
  토큰·비밀번호·인증 헤더, 사용자의 실제 이용 내역·계정 번호, 요청·응답 본문,
  전체 GitOps 입력이나 환경 변수를 복사하지 않는다.

## 원장과 증빙 파일

**인프라 증빙 전용 비공개 S3 사용 방향은 합의됐다.** AI 모델, 지자체 이관 원본 및 Terraform 상태 저장소와
분리한다. 이번 구현은 메모리 내 증빙 계약만 검사한다. 실제 버킷·IAM·Pod Identity·S3 통신 및
보존 기간·파기 정책은 추가하지 않았다.

논리 경로는 `demo/teardown/{tenantId}/{evidenceId}/`다. 세 자리 지자체 번호를 유지하고
증빙 번호는 경로 후보에서 영문·숫자·하이픈·밑줄만 허용한다. 잘못된 식별자는 치환하지 않고 거부한다.

| 파일 후보 | 보관 내용 | 검증 |
| --- | --- | --- |
| `verified.json` v2 | 실행 번호와 결과 지문, 검증 이벤트 본문, 확인자와 시각, Git SHA와 ReplicaSet UID, Pod별 요청 기록 | 현재 원장의 유효 증빙과 전체 검증 입력을 대조하고 최초 1회 생성 |
| `invalidated.json` v1 | 최초 무효화 사유·시각과 대상 증빙의 지문 | 원본과 지자체·증빙 번호·종료 적용 번호·검증 차수를 대조하고 별도 생성 |

1. [원장](../scripts/gitops/tenant_lifecycle.py)은 현재 작업과 차단 이력, 유효 증빙과 무효화를 판단한다.
   재시작 시 외부에 따로 보존한 최신 지문과 버전 4의 원장을 대조한다. 이전 버전은 기록을 대조해
   복구할 때까지 보류한다. 증빙 파일을 읽는 행위로 실행을 승인하거나 원장의 차단 상태를 해제하지 않는다.
2. 합성 시험에서는 객체 키와 정규화한 JSON 문자열을 한 쌍으로 묶어 SHA-256 지문을 반환한다.
   검증 시 별도로 보관한 지문과 비교한다. 지문은 확인자 인증을 대체하지 않는다.
   원본 유실·변조·경로 불일치 또는 선행 기록 부재 시 실행을 보류하고 원장과 대조한다.

## 무효화 통지와 역순 수신

1. 계획한 설정 변경·원복·Pod 교체 전, 예기치 않은 변화나 시민 조회 가능 상태 변경 감지 즉시
   철거를 막고 기존 증빙을 무효화한다. 최종 잠금을 잃어도 최초 기록과 시각은 유지한다.
2. `infra-deployer`가 EV-INF-05에 `tenantId`·`endAppliedNo`·`verifyRound`·`evidenceId`와
   `reason`·`invalidatedAt`을 담는다. 사유는 `CONFIG_CHANGED`·`ROLLBACK`·`POD_REPLACED`와
   [추가 합의](https://github.com/MoDuTa/backend/issues/261#issuecomment-8175111352)한
   `HISTORY_ACCESS_CHANGED`다. 사유가 불명확하면 추정하지 않고 통지 대기로 남긴다.
   최초 통지 원본의 전달 확인까지 철거와 재승인을 보류한다. 재시작 후에도 미전달 기록을 유지한다.
3. 같은 `eventId`의 재전송은 최초 내용과 대조한다. 같은 `evidenceId`의 완료 중복은 새 권한을
   만들지 않는다. EV-INF-05가 먼저 도착해도 해당 번호의 무효화를 기록한다. 이때 `verifyRound=null`도
   미배포를 입증하지 않는다. 늦은 EV-INF-04로 해당 증빙을 되살리거나 누락된 원본을 만들지 않는다.
4. 같은 차수의 증빙 A를 무효화하고 B를 발급했다면, A에 대한 뒤늦은 통지나 중복은 B와 Rental 차수를
   무효화하지 않는다. [시민 탈퇴 이후 보류와 원복](tenant-checks.md#시민-탈퇴-이후-보류와-원복)에 따라
   같은 차수 유지와 새 차수 전환을 구분한다. 두 Pod 재검증·새 증빙·담당자 확인·Tenant 명시적 재승인 후
   삭제 직전 [최신 승인·상태·잠금 검사](tenant-checks.md)를 다시 통과해야 한다. 철거 후에도 이력을 유지한다.

## 운영 승인 전 결정할 사항

통합 시험 이후 Gateway 대상 Pod 조회 방식과 최소 권한, 검증 JSON 원본 수집·전달 세부 방식을 정한다.
S3 저장 주체·접근 권한, S3 및 Pod Identity 추가 통신 범위, 보존 기간·파기 정책도 미정이다.
지자체 간 격리와 승인자·기록자 분리, 덮어쓰기 방지, 복구·감사·암호화 방식과 비용을 함께 검토한다.
[회귀 시험](../scripts/gitops/test_tenant_evidence.py)은 복사·유실·변조, 중복 쓰기 및 무효화 연결을
합성 자료로 검사한다. 실환경의 동시 쓰기 차단, 원장과 파일 사이의 부분 실패 복구,
권한 격리와 지자체 철거 이후의 조회는 승인 후 별도로 시험한다.
