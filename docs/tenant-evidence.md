# Gateway 검증 결과 전달과 철거 증빙 보관

2026년 12월 28일 [백엔드 #259](https://github.com/MoDuTa/backend/issues/259)와
[#261](https://github.com/MoDuTa/backend/issues/261)에서 정한 역할 분리와 작업별 JSON 전달을 따른다.
인프라는 `evidenceId`별 검증 원본, 최종 확인자·시각과 무효화 이력을 관리한다.
Tenant는 [#262](https://github.com/MoDuTa/backend/issues/262)에 따라 자체 철거 조건을 확인하고
철거 `jobId`와 증빙을 연결해 승인·무효화·재승인 이력을 관리한다. Tenant는 원본 S3를 직접 읽지 않는다.

## 작업별 전달 절차

두 실행 주체와 JSON 전달은 합의됐다. [백엔드 #243](https://github.com/MoDuTa/backend/issues/243)에 따라
`infra-ops`의 검증 Job에서 `central`의 Gateway Pod 두 대 각각으로 TCP 8080을 허용하는 설계도 확정됐다.
[NetworkPolicy](vault-infra.md)는 같은 송신 주체 조건에서 네임스페이스 `infra-ops`와
`app.kubernetes.io/name=infra-gateway-verifier`를 함께 대조한다. 실제 적용은 비활성 상태다.
다음 Pod 조회·수집·전달 경로는 **인프라 설계안**이다.

1. 승인된 GitOps 관측 주체가 최소 권한으로 `central`의 두 Gateway Pod UID·주소와 실제 적용 버전을
   확인한다. 검증 실행 번호와 대상 정보를 해당 작업에만 읽기 전용으로 전달한다.
2. `infra-ops`의 `infra-gateway-verifier` Job은 두 Pod를 개별 주소로 직접 확인한다.
   Service 호출만 반복하면 같은 Pod에 도달할 수 있다. 결과는 작업별 JSON으로 남긴다.
   이 시점에 철거 `jobId`는 없어도 된다. Job은 Tenant API·Kafka·RDS·Redis에 접근하지 않는다.
3. 별도 수집 주체가 실제 실행 주체·종료 코드·대상과 네 요청의 독립 추적 기록을 대조한다.
   인프라 담당자가 원본을 최종 확인하면 승인된 결과와 별도 확인 기록을 읽기 전용으로 전달한다.
4. `infra-deployer`가 실행 번호별 결과를 승인 원본 및 최신 GitOps 관측과 대조한 뒤에만
   EV-INF-04를 발행한다. 두 실행 주체 모두 Pod 조회용 Kubernetes API나 S3 직접 권한이 없다.
   Git 반영과 Argo CD 동기화는 별도 GitOps 실행 주체가 맡는다.

## 검증용 시민 계정과 세션

Account 담당자가 검증용 시민 계정을 준비하고 Rental 담당자가 해당 시민의 이용 내역을 준비한다.
인프라 담당자는 승인된 로그인 절차로 유효한 `CITIZEN` 일반 세션의 Access Token을 확보하고,
해당 검증 Job에만 한정해 전달한다. 비밀번호·Refresh Token·인프라 내부 호출 토큰은 전달하지 않는다.
두 Pod의 지역·중앙 요청 네 건을 **한 세션에서 같은 시민의 같은 이용 내역**으로 검증한다.
Pod별 별도 로그인은 금지한다. 401·403, 세션 만료, 인증정보 누락, 시민 또는 이용 내역 불일치는
검증 실패로 처리하고 EV-INF-04 발행과 철거를 보류한다.

[오프라인 검사](../scripts/gitops/tenant_evidence.py)는 로그인이나 API 호출 없이 합성 결과만 대조한다.
별도로 수집한 `accessCheck`에서 실행 번호·네 요청 번호·익명 이용 내역 참조를 확인하고, 인증과 세션
유지 여부를 검사한다. 인증정보·세션 식별자·개인정보는 로그나 JSON에 저장하지 않는다.
검증 Job 결과, 이벤트, 원장과 보관 원본에는 `accessCheck`도 포함하지 않는다.

## 작업별 JSON과 별도 확인 기록

| 구분 | 합성 자료의 필드와 검사 |
| --- | --- |
| 작업별 JSON | `executionId`, `tenantId`, `endAppliedNo`, `verifyRound`, `evidenceId`, `pods`만 허용한다. 모의 실행 번호는 소문자 16진수 64자리다. |
| Pod별 결과 2건 | `podUid`, `configVersion`, `checkedAt`, `captureComplete`, `otherTenantsPassed`, `regional`, `central`을 대조한다. |
| 각 요청 | `requestId`, `historyRef`, `checkedAt`, `route`, `status`, `servedBy`와 함께 지역 `forwards`가 비었고 중앙 `forwarded`가 참인지 확인한다. |
| 별도 확인 기록 | 확인자·최종 확인 시각, 승인 여부, 검토 대상 및 추적 기록의 지문을 보관한다. 실행 번호·JSON·확인 기록을 함께 묶은 지문을 수집 주체의 기록과 대조한다. |

누락·잘림·중복 키·변조·다른 실행 자료 혼입을 거부한다. 재시작 후에도 과거 실행 번호와
요청 번호를 새 증빙에 재사용할 수 없다. 검증 결과만 있고 승인 원본이나 실제 상태를 대조할 수 없으면
검증 완료와 철거를 보류한다.

## 검증 원본의 범위

각 Pod에서 **같은 이용 내역**의 [지역 상세](https://github.com/MoDuTa/backend/blob/ffdf86abfd0df041ff51145f16f02991e24ccef5/docs/gateway/Gateway_API명세서.md#rt-gwy-06)와
[중앙 상세](https://github.com/MoDuTa/backend/blob/ffdf86abfd0df041ff51145f16f02991e24ccef5/docs/gateway/Gateway_API명세서.md#rt-gwy-14)를
각각 요청한다. 네 요청의 추적 번호는 모두 달라야 한다. 같은 내역인지는 합성 시험에서 단일 대조용 참조
`historyRef`로 확인한다. 운영 환경의 참조 발급·폐기 방식은 별도로 정한다.

- [원본 검사](../scripts/gitops/tenant_checks.py)는 요청별 한국 시각과 상태 코드, 실제 응답 출처를
  해당 Pod의 GitOps 관측과 대조한다. 지역 410은 완전한 수집 기록과 빈 전달 목록이 있어야 인정한다.
  중앙 200은 중앙 Rental에서 처리한 증빙이 필요하다. 다른 지자체의 기존 조회도 정상이어야 한다.
- 요청 시각은 해당 Pod 확인 시각 이하여야 하고 두 Pod 확인을 마친 뒤 담당자가 최종 확인한다.
  이때의 `confirmedAt`이 검증 완료 이벤트의 `verifiedAt`이다.
  내부 기록은 [이벤트](tenant-topics.md)의 일곱 Gateway 결과 필드에 추가하지 않는다.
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
| `verified.json` | 실행 번호와 결과 지문, 검증 이벤트 본문, 확인자와 시각, Git SHA와 ReplicaSet UID, Pod별 요청 기록 | 현재 원장의 유효 증빙과 전체 검증 입력을 대조하고 최초 1회 생성 |
| `invalidated.json` | 최초 무효화 사유·시각과 대상 증빙의 지문 | 원본과 지자체·증빙 번호·종료 적용 번호·검증 차수를 대조하고 별도 생성 |

1. [원장](../scripts/gitops/tenant_lifecycle.py)은 현재 작업과 차단 이력, 유효 증빙과 무효화를 판단한다.
   철거 작업 번호에 승인·재승인 결과와 해당 증빙의 위치·지문을 연결한다. 증빙 파일을 읽는 행위로
   실행을 승인하거나 원장의 차단 상태를 해제하지 않는다.
2. 합성 시험에서는 객체 키와 정규화한 JSON 문자열을 한 쌍으로 묶어 SHA-256 지문을 반환한다.
   검증 시 별도로 보관한 지문과 비교한다. 지문은 확인자 인증을 대체하지 않는다.
   원본 유실·변조·경로 불일치 또는 선행 기록 부재 시 실행을 보류하고 원장과 대조한다.
3. 설정 변경·원복·Pod 교체를 계획했다면 변경 전에, 예기치 않은 변화를 관측하면 즉시
   기존 증빙을 무효화하고 철거를 차단한다. 최종 잠금을 잃어도 무효화는 유지한다.
   `infra-deployer`가 그 후 EV-INF-05를 발행한다. 전송 실패·결과 불명확 시 철거를 보류하고
   재시작 후에도 미전달 기록을 유지한다. 재전송이나 지연된 EV-INF-04로 기존 증빙을 되살리지 않는다.
   먼저 도착한 무효화는 원장에 유지하며 누락된 원본이나 사유를 만들어 내지 않는다.
   두 Pod를 재검증하고 새 증빙 번호로 담당자 확인과 Tenant의 명시적 재승인을 받는다.
   삭제 직전 [최신 승인·상태·잠금 검사](tenant-checks.md)를 다시 통과해야 한다.
   철거가 끝나도 이전 번호의 기록은 유지한다.

## 운영 승인 전 결정할 사항

통합 시험 이후 Gateway 대상 Pod 조회 방식과 최소 권한, 검증 JSON 원본 수집·전달 세부 방식을 정한다.
S3 저장 주체·접근 권한, S3 및 Pod Identity 추가 통신 범위, 보존 기간·파기 정책도 미정이다.
지자체 간 격리와 승인자·기록자 분리, 덮어쓰기 방지, 복구·감사·암호화 방식과 비용을 함께 검토한다.
[회귀 시험](../scripts/gitops/test_tenant_evidence.py)은 복사·유실·변조, 중복 쓰기 및 무효화 연결을
합성 자료로 검사한다. 실환경의 동시 쓰기 차단, 원장과 파일 사이의 부분 실패 복구,
권한 격리와 지자체 철거 이후의 조회는 승인 후 별도로 시험한다.
