# Tenant 작업 직전 조회와 Gateway 철거 증빙

2026년 12월 28일 협의 내용을 반영한 **오프라인 검사**다. [검사 코드](../scripts/gitops/tenant_checks.py)는
전달받은 모의 응답과 GitOps 관측을 검사한다. 실제 토큰 발급, API 연결, 철거 권한과 운영 승인은 비활성 상태다.

## 합의된 두 조회와 확인 대기 항목

| 호출 시점 | 허용 경로 | 실행에 필요한 판정 |
| --- | --- | --- |
| 배포 및 재시도 직전 | `GET /internal/tenant/tenants/{tenantId}/deployment-jobs/{jobId}/eligibility` | 요청한 지자체와 작업이 현재 대기 작업이고 실행 가능해야 한다. |
| 철거 직전 | `GET /internal/tenant/tenants/{tenantId}/teardown-jobs/{jobId}/approval` | 요청한 지자체·철거 작업을 Tenant가 승인하고 최신 검증 증빙과 차수가 모두 일치해야 한다. |

두 GET만 인프라 전용 호출 후보로 관리한다. `X-Internal-Service` 식별자는 `infra`이며
`X-Internal-Token`은 승인 이후 `infra.central`의 전용 `MODUTA_INTERNAL_TOKEN`에서만 읽는다.
Tenant 검증용 파일은 `/etc/moduta/hashes/infra.central`이다. 공통 인증 코드·허용 호출자 등록과 실제 실행 주체는
추가 협의 대상이다. [공급 후보](../scripts/gitops/vault_infra.py)의 모의 입력으로 업무 Pod에 호출 권한을 부여하지 않는다.

- **기존 명세**에서 [Tenant EV-TNT-06](https://github.com/MoDuTa/backend/blob/e668d201409320e1079ea91929fcfa2f207e8729/docs/tenant/Tenant_API명세서.md#ev-tnt-06)은
  배포 작업을 현재 배포 번호에, 철거 작업을 철거 검증 이력에 각각 연결한다. 두 GET의 응답 형식은 해당 명세에 아직 없다.
- **배포 조회 합의**에 따라 Tenant는 작업 종류, 현재 작업 일치, `WAITING`, 등록 취소·배포 중단·운영 종료·철거 대상 여부를
  내부에서 판단한다. 인프라는 자체 중단·철거 원장을 별도로 검사한다. 모의 응답의 `data`에는
  `tenantId`, `jobId`, `currentJobId`, `jobStatus`, `isExecutable`, `reasonCode`, `checkedAt`을 사용한다.
  성공 사례는 작업 번호 두 개가 일치하고 상태가 `WAITING`, 실행 가능 값이 `true`인 경우다.
  이 응답 필드 집합은 시험용 제안이다. Tenant 내부 판정 조건마다 별도 응답 필드가 있다고 가정하지 않는다.
- **철거 승인 API 제안 수용**에 따라 `data`의 `tenantId`, `jobId`와 `isApproved=true`를 확인한다.
  최신 유효 증빙의 `evidenceId`, `endAppliedNo`, `verifyRound`를 모두 대조하고 `reasonCode`, `checkedAt`도 검사한다.
  승인 전 확인한 배포 조회 결과로 철거를 시작할 수 없다.
- **백엔드 구현과 운영 검증 대기** 중에는 HTTP 200과 `reasonCode=null`인 합성 성공 사례만 사용한다.
  사유별 코드, 재확인 허용 조건, 통신 시간 제한과 시계 오차 허용 범위는 미정이다. 무응답, 인증·권한 오류,
  시간 초과, 누락·타입 오류, 번호 불일치와 부정 응답은 모두 보류한다. 이전 성공으로 대체하지 않는다.

지자체 번호는 앞자리 0을 유지한 세 자리 문자열이다. API와 Kafka 시각은 `2026-12-28T14:00:00+09:00` 형식을 쓴다.
모의 전송 함수는 매 시도마다 새로 호출하며 `checkedAt`을 그 시도의 고정 시각과 비교한다. 이는 실제 왕복 시간이나
허용 오차를 정하는 운영 규칙이 아니다. [작업 원장](../scripts/gitops/tenant_lifecycle.py)은 작업 종류·번호와
사용한 응답 시각을 기록해 같은 판정의 재사용을 차단한다. GitOps 승인 만료와 Kubernetes 내부 시각 형식은 유지한다.

## Gateway 확인 순서

[백엔드 #152](https://github.com/MoDuTa/backend/issues/152)는 확인 당시 열려 있었다.
[Gateway 설정](https://github.com/MoDuTa/backend/blob/e668d201409320e1079ea91929fcfa2f207e8729/gateway/src/main/resources/application.yaml#L6)은
`classpath:routes.yaml`을 가져온다. 인프라의 `/etc/moduta/routes/routes.yaml` 마운트만으로
프로세스가 설정을 읽었다고 판단하지 않는다. 실제 파일 로딩과 조회 전환을 확인하기 전에는 철거를 보류한다.

1. 전체 서비스의 보존·이관·마감 대조·정리 결과와 중앙 Rental의 조회 전환 기록을 확인한다.
   [Gateway D-GWY-19](https://github.com/MoDuTa/backend/blob/e668d201409320e1079ea91929fcfa2f207e8729/docs/gateway/Gateway_기능명세서.md)와
   [기존 배포 절차](../argocd/README.md)에 따라 동일한 설정을 Gateway 두 대에 순차 반영한다.
2. [기존 배포 판정](../scripts/gitops/release.py)의 `judge`로 승인·이력·작업 잠금·설정·이미지·ReplicaSet과
   응답 주체를 재검증한다. 렌더링된 Deployment가 마운트한 `gateway-routes-…` ConfigMap 이름을 모의
   `configVersion`으로 사용한다. 운영에서는 실제 프로세스의 적용 버전과 이 이름의 대응을 별도로 입증해야 한다.
3. 각 Pod에 [지역 상세 RT-GWY-06과 중앙 상세 RT-GWY-14](https://github.com/MoDuTa/backend/blob/e668d201409320e1079ea91929fcfa2f207e8729/docs/gateway/Gateway_API명세서.md#rt-gwy-06)를
   서로 다른 요청으로 실행한다. 지역 상세는 410과 실제 하위 전달 0건을 둘 다 확인한다. 요청별 송신 기록의
   수집 범위가 불완전하다면 빈 목록을 0건으로 인정하지 않는다. 중앙 상세는 200과 중앙 Rental의 처리 기록을
   연결한다. 다른 지자체의 기존 조회와 서비스 응답도 확인한다.
4. 독립적으로 수집한 두 Pod의 요청 추적 기록, 원래 GitOps 배포 증빙, 이벤트 본문을 검토한다.
   인프라 담당자의 신원·최종 확인·시각과 검토 대상의 지문을 `evidenceId`에 묶어 보관한다.
   두 Pod 검사 이후 담당자가 확인하고 그 후에만 검증 완료 이벤트를 발행한다. 모의 자료의 지문은 신원 인증을 대체하지 않는다.
5. Tenant가 최종 조건과 중복 여부를 검사하고 새 철거 작업을 발급하면 EV-TNT-06 요청을 처리한다.
   실제 삭제 직전에는 Git 쓰기·병합·재동기화를 차단하고 승인 GET 전후로 유효한 증빙과 현재 설정·Pod UID를
   대조한다. 설정 변경·원복·Pod 교체 시 기존 증빙을 무효화한다. 같은 설정 이름으로 돌아와도 새 검증,
   담당자 확인, 새 증빙 번호와 Tenant의 명시적 재승인 전에는 철거하지 않는다.
6. 실패 시 원본을 유지하고 Gateway 설정부터 복구한 후 중앙 조회 전환 기록을 대조한다.
   철거 후에도 이전 지자체 번호의 중앙 조회를 보존하고 [회수 절차](vault-rotation.md)에 따라 잔여 권한을 검사한다.
   실환경의 동시성 제어, 분산 잠금, 영구 보관과 실제 응답 출처 확인은 운영 승인 이후 검증한다.

## 검증 완료 이벤트와 내부 증빙의 구분

`gatewayResults`는 서로 다른 두 Pod의 다음 일곱 필드만 담는다.

| 필드 | 타입 | 성공 조건 |
| --- | --- | --- |
| `podUid` | 문자열 | 실제 관측한 두 Pod UID와 일치 |
| `configVersion` | 문자열 | 양쪽 모두 승인된 적용 버전과 일치 |
| `regionalDetailStatus` | 정수 | 410 |
| `regionalForwardCount` | 정수 | 0 |
| `centralDetailStatus` | 정수 | 200 |
| `otherTenantsPassed` | 불리언 | `true` |
| `checkedAt` | 문자열 | 한국 시각 ISO 8601, 담당자 확인 시각 이하 |

요청 식별자와 전달 기록, 실제 중앙 응답 출처, 담당자 확인 기록은 내부 증빙에 보관한다.
[회귀 시험](../scripts/gitops/test_tenant_checks.py)은 기존 GitOps 모의 배포와 독립 관측을 사용한다.
설정·Pod 불일치, 지역 전달 발생, 중앙 처리 주체 오류와 담당자 확인 누락은 정상 상태 코드가 있어도 거부한다.
