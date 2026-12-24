# 모두타 배포 방식 결정 기록

**WBS 1.2.1.2 · 2026-12-23 백엔드·Tenant 담당 회신 반영 · v3 · 인프라 취합 나유성**

**결론**　앱과 관리자 웹은 공통 API 주소를 사용한다. Gateway가 요청별 규칙에 따라 중앙 서비스 또는 대상 지자체의 서비스로 전달한다. 지역 모듈은 같은 이미지를 재사용하고 서울과 대전에서 각각 실행한다. 이렇게 하면 지역을 추가할 때 표준 API를 유지하면서 지역별로 배포·복구할 수 있다.

## 1. 백엔드와 인프라의 배포 기준

[12월 22일 결정 기록](https://github.com/MoDuTa/backend/blob/d990b334dd585fd974c98a34786bb59751ef25c0/docs/%EA%B2%B0%EC%A0%95_%EA%B8%B0%EB%A1%9D.md#L380-L386)과 [배포 주소 규칙](https://github.com/MoDuTa/backend/blob/d990b334dd585fd974c98a34786bb59751ef25c0/docs/%EB%B0%B1%EC%97%94%EB%93%9C_%EB%94%94%EB%A0%89%ED%84%B0%EB%A6%AC_%EC%84%A4%EA%B3%84.md#L908-L934)에 12월 23일 백엔드팀 회신을 반영했다. 아래에는 합의한 설계와 향후 검증 기준을 기록한다. [내부 ALB용 Ingress](../kubernetes/ingress/)는 구성돼 있다. [Gateway의 현재 코드](https://github.com/MoDuTa/backend/tree/2c4172e85b7417dbe24dad88f77c0f38f884544e/gateway/src/main)는 기본 실행 구성이며, 경로별 전달과 AWS 환경에서의 통합 시험은 아직 남아 있다.

| 항목 | 합의한 내용 |
|---|---|
| 외부 API 진입 | 내부 ALB가 `/api`를 유지해 Spring Cloud Gateway로 보낸다. Gateway가 앞의 `/api`를 한 번 제거한다. |
| 중앙과 지역 | 중앙 12종을 `central`에 둔다. 지역 7종은 지자체별 `region-{번호}`에서 실행한다. 백엔드 규격의 예시는 서울 `001`, 대전 `002`다. 실제 적용 전 등록 번호와 대조한다. |
| 서비스 이름과 포트 | 백엔드 Service와 컨테이너는 `8080`을 쓴다. `rental-central`과 `rental-regional`은 서로 다른 이미지이며, 두 Service 이름은 모두 `rental`이다. |
| 배포·철거 요청 | tenant가 Kafka로 `EV-TNT-06`을 발행한다. 인프라가 결과 `EV-INF-01`을 발행하면 tenant가 대상 지역·작업 번호·작업 종류를 대조한다. |
| 통신 범위 | 지역 서비스는 자기 지역과 중앙에 필요한 업무 호출만 한다. 서울과 대전 간 직접 호출은 양방향 차단한다. 중앙 Gateway·중앙 rental 등에서 각 지역으로 필요한 호출은 허용한다. |
| 단말·비콘·결제대행 | 중앙 simulator 하나가 세 역할을 맡는다. 내부 단말 메시지는 CloudFront와 ALB를 거치지 않고 Gateway의 `/device/*`로 전송한다. 외부 `/api/device/*`는 WAF 구축 후 차단한다. |
| 데이터 구조 변경 | 배포 시 DB를 쓰는 모듈은 같은 이미지의 전용 Flyway Job이 성공한 후 업무 Pod를 교체한다. 실행 계정과 구조 변경 계정을 분리한다. |

## 2. 공통 주소에서 지역을 고르는 방법

다음 표는 명세에 따른 **검증 예시**다. 지자체 관리자 요청은 해당 지역에 소속된 정상 세션을 전제한다. `X-Tenant-ID`는 대상 지역이므로 해당 값만으로 접근 권한을 부여하지 않는다.

| 요청 | 지역 선택 기준 | 기대 결과 |
|---|---|---|
| `GET /api/tenant/tenants` | 중앙 목록 조회 | `tenant.central:8080` |
| `GET /api/admin/station/stations` | 서울 관리자, `X-Tenant-ID: 001` | `station.region-001:8080` |
| 같은 대여소 목록 경로 | 대전 관리자, `X-Tenant-ID: 002` | `station.region-002:8080` |
| 같은 대여소 목록 경로 | 서울 관리자가 `002` 요청 | `403 GWY_TENANT_MISMATCH`로 거절하고 지역 서비스에 전달하지 않는다. |
| `POST /api/me/rental/rent-tickets` | 시민이 `001`을 지정 | `rental.region-001:8080`에서 처리한다. 전국 중복 대여 확인은 `rental.central:8080`이 맡는다. |
| 내부 가상 단말의 `POST /device/rental/bikes/{bikeNo}/events` | 자전거 식별번호 앞 세 자리 | 내부 Gateway에서 해당 지역 rental로 전달한다. 실물 단말 도입 전 외부 단말 경로는 WAF 차단 대상으로 둔다. |

헤더가 필수인 일반 지역 요청에서 누락·형식 오류는 400, 미등록 번호는 404, 철거된 지역은 410으로 처리한다. 중앙 이용 내역 조회 등 별도 규칙은 [Gateway 명세](https://github.com/MoDuTa/backend/blob/d990b334dd585fd974c98a34786bb59751ef25c0/docs/gateway/Gateway_API%EB%AA%85%EC%84%B8%EC%84%9C.md#L88-L114)를 따른다.

## 3. 표준 지자체 한 곳을 추가할 때

기존 API·데이터 형식·단말 규격을 지원한다는 조건에서 **애플리케이션 코드 변경 없이 배포 설정으로 추가**하는 것을 목표로 한다. 새 프로토콜이나 데이터 변환이 필요하면 별도 개발 범위로 기록한다.

1. **등록**　Tenant가 지역 등록 시 배포 작업을 생성하고 `EV-TNT-06`으로 요청한다. 인프라는 지자체 번호와 작업 번호를 확인하고 같은 작업을 중복 실행하지 않는다. 등록, 배포 성공, 시민 이용 활성화를 각각 기록한다.
2. **지역 구성**　새 지자체용 Kustomize overlay와 네임스페이스에 지역 7종의 이미지 버전, `moduta.tenant-id`, 배치 조건, DB 스키마·계정, 토픽·소비 그룹과 권한을 준비한다. Argo CD 대상 경로를 연결한다.
3. **중앙 연동**　지역 이벤트를 받는 중앙 billing, mileage, notification, simulator, statistics, tenant, 중앙 rental의 `MODUTA_TENANTS`에 새 번호를 반영한다. 기존 지역 구독을 유지하며 설정이 변경된 서비스들을 순차 재기동한다.
4. **라우팅**　번호별 주소와 전환·철거 설정을 반영한 뒤 Gateway를 한 대씩 재기동한다. 두 인스턴스에서 각각 신규 경로, 기존 경로, 다른 지역 관리자 차단을 확인한다.
5. **검증 및 결과 전달**　인프라가 지역 7종의 정상 실행과 DB 연결, 두 Gateway의 지역 전달을 확인한 뒤 `EV-INF-01`로 성공 또는 실패를 알린다. tenant는 `tenantId`, `jobId`, `jobType`이 일치하는 현재 대기 작업에 한 번만 결과를 반영한다. 배포가 끝나도 정책·자산·계정 등 활성화 점검을 별도로 거친다.

**검증 예시**　서울의 지역 rental 버전만 바꾼 경우 대전과 중앙의 렌더링 결과가 동일해야 한다. 문제가 생기면 서울의 해당 이미지 태그만 [이전 검증 버전으로 복원](../README.md#서울만-변경하기)하고, DB 호환성과 기존 경로를 확인한다.

## 4. 지자체 배포·중단·철거에 대한 합의

2026년 12월 23일 Tenant 담당자와 다음 절차에 합의했다. 여기서 **중단**은 특정 배포 작업을 멈추는 절차이고, **철거**는 보존 검증을 마친 기존 지역의 자원을 정리하는 절차다.

| 상황 | Tenant의 책임 | 인프라의 책임 |
|---|---|---|
| 철거 | 모든 서비스의 보존·이관과 [조회 전환 검증](#철거-전-조회-전환과-검증)을 마친 뒤 `EV-TNT-06`으로 `TEARDOWN`을 요청한다. | 대상 번호와 증빙을 재확인한다. 해당 번호의 지역 서비스와 전용 스키마만 철거하고 실제 결과를 `EV-INF-01`로 회신한다. |
| 배포 중단 | 기존 `tenantId`와 대상 배포 `jobId`를 지정해 별도로 중단을 요청한다. | 대상 작업의 실행 여부와 생성된 자원을 확인한다. 이미 배포가 끝났다면 실제 완료 상태를 회신한다. 중단 요청만으로 자원을 삭제하지 않는다. |
| 중단이 늦게 도착 | 이미 배포된 상태라면 보존·이관 검증을 거쳐 후속 철거 절차를 진행한다. | 이미 완료한 배포를 중단 성공으로 바꾸지 않는다. 후속 철거 요청이 왔을 때 철거 조건을 다시 확인한다. |
| 실제 재배포 | 인프라의 장애 원인 해소를 확인한 뒤 새 `jobId`를 발급해 요청한다. | 기존 작업의 중복 실행을 막고 새 요청이 유효할 때만 배포한다. |
| 결과 전달만 실패 | 기존 작업과 대조해 같은 결과를 한 번만 반영한다. | 기존 `jobId`와 저장한 처리 결과로 `EV-INF-01`만 다시 전송한다. 배포를 반복하지 않는다. |

### 철거 전 조회 전환과 검증

중앙 Rental은 이전 번호의 **상세 조회처**를 기록하고, Gateway는 **지역 요청을 전달할지** 결정한다. [D-GWY-19](https://github.com/MoDuTa/backend/blob/2c4172e85b7417dbe24dad88f77c0f38f884544e/docs/gateway/Gateway_%EA%B8%B0%EB%8A%A5%EB%AA%85%EC%84%B8%EC%84%9C.md#L428)에 따라 중앙 Rental에 먼저 기록한 뒤 두 Gateway에 설정을 배포한다.

1. **인계 검증**　종료 후 업무를 정리하는 동안 [중앙 MASTER의 지역 신고 경로](https://github.com/MoDuTa/backend/blob/2c4172e85b7417dbe24dad88f77c0f38f884544e/docs/gateway/Gateway_%EA%B8%B0%EB%8A%A5%EB%AA%85%EC%84%B8%EC%84%9C.md#L53-L56)를 유지한다. 마감 대조와 데이터 보존·이관을 마치고 지역 원본과 중앙 데이터의 건수·번호·최종 차수·상세, 권한별 조회 결과를 대조한다. [F-RNT-34](https://github.com/MoDuTa/backend/blob/2c4172e85b7417dbe24dad88f77c0f38f884544e/docs/rental/Rent_%EA%B8%B0%EB%8A%A5%EB%AA%85%EC%84%B8%EC%84%9C.md#L2490-L2495)에 따라 통과한 검증 차수를 확인한다. 전환 후 실제 중앙 상세 조회는 5단계에서 별도로 검증한다.
2. **중앙 전환 요청**　지역 Rental 운영 작업이 중앙 Rental의 [API-RNT-54](https://github.com/MoDuTa/backend/blob/2c4172e85b7417dbe24dad88f77c0f38f884544e/docs/rental/Rent_API%EB%AA%85%EC%84%B8%EC%84%9C.md#L3125-L3150)에 `POST /internal/rental-history/handovers/{prevTenantId}/switches`로 `SWITCH`를 요청한다. 이전 지자체 번호(`prevTenantId`), 종료 적용 번호(`endAppliedNo`), 통과한 검증 차수(`verifyRound`)를 대조하고 응답의 `data.prevTenantId`가 이전 번호와 일치하고 `data.isSwitched=true`인지 확인한다. 무응답이면 같은 작업을 멱등하게 재시도한다. 완료 여부가 불명확하면 다음 단계로 넘어가지 않는다.
3. **조회처 확인**　중앙 전환 기록이 생기면 이전 번호의 목록에 `detailSource=CENTRAL`이 표시된다. API는 Gateway 설정을 바꾸지 않는다. 각 Gateway에 새 설정을 적용하기 전까지 해당 인스턴스를 통해 지역과 중앙 양쪽에서 상세를 조회할 수 있다.
4. **Gateway 순차 배포**　이전 번호의 이용 내역 중앙 전환과 지역 전달 차단을 한 설정으로 묶어 한 대씩 배포한다. 첫 번째 인스턴스가 정상인지 확인한 뒤 두 번째에 적용하고 상태를 확인한다. [지역 상세 경로 `RT-GWY-06`](https://github.com/MoDuTa/backend/blob/2c4172e85b7417dbe24dad88f77c0f38f884544e/docs/gateway/Gateway_API%EB%AA%85%EC%84%B8%EC%84%9C.md#L167)가 `410`을 반환하면 앱이 이전 번호로 [중앙 경로 `RT-GWY-14`](https://github.com/MoDuTa/backend/blob/2c4172e85b7417dbe24dad88f77c0f38f884544e/docs/gateway/Gateway_API%EB%AA%85%EC%84%B8%EC%84%9C.md#L175)를 호출한다. [Gateway는 요청을 자동 재전송하거나 리다이렉트하지 않는다](https://github.com/MoDuTa/backend/blob/2c4172e85b7417dbe24dad88f77c0f38f884544e/docs/gateway/Gateway_API%EB%AA%85%EC%84%B8%EC%84%9C.md#L21).
5. **두 인스턴스 검증**　두 Gateway 각각에서 이전 번호의 실제 중앙 이용 내역 상세 조회 성공, 지역 요청 차단(`410`), 다른 지역의 정상 동작을 확인한다. 한 대라도 실패하거나 증빙이 부족하면 철거를 보류하고 지역 원본·서비스·전용 스키마를 유지한다. [검증 결과를 Tenant에 인계하는 방식](https://github.com/MoDuTa/backend/blob/2c4172e85b7417dbe24dad88f77c0f38f884544e/docs/gateway/Gateway_API%EB%AA%85%EC%84%B8%EC%84%9C.md#L438)은 협의 중이다.
6. **철거 요청과 회신**　모든 서비스의 검증과 인계 조건이 충족되면 Tenant가 `EV-TNT-06`으로 `TEARDOWN`을 요청한다. 인프라는 이전 번호, 보존 증빙과 두 Gateway의 결과를 재확인한다. [이전 배포와 GitOps 동기화에 의한 재생성](#5-요청-순서가-바뀌어도-이전-배포를-막는-기준)을 차단한 뒤 [해당 번호의 지역 서비스와 전용 스키마만 철거](https://github.com/MoDuTa/backend/blob/2c4172e85b7417dbe24dad88f77c0f38f884544e/docs/tenant/Tenant_%EA%B8%B0%EB%8A%A5%EB%AA%85%EC%84%B8%EC%84%9C.md#L1961-L1963)한다. 잔여 자원과 두 Gateway의 경로를 확인하고 `EV-INF-01`로 실제 결과를 회신한다.

위 절차는 철거 요청의 선행 조건을 정한다. [Tenant 명세의 구체적인 발행 시점](https://github.com/MoDuTa/backend/blob/2c4172e85b7417dbe24dad88f77c0f38f884544e/docs/tenant/Tenant_API%EB%AA%85%EC%84%B8%EC%84%9C.md#L2804-L2808)은 후속 협의 사항이다.

중앙 이력 조회 전환만으로는 구독을 해제하지 않는다. 철거 작업자는 기존 소비 중지를 확인하고 중앙 소비자 7종의 `MODUTA_TENANTS`를 서비스별로 갱신해 순차 재기동한다. 철거 완료 후 각 소비자의 다음 배포와 복구는 [서비스별 구독 승인](../argocd/README.md#중앙-소비자-구독-승인)에 따라 활성 번호만 반영한다. 서울 철거 시 `002`, 대전 철거 시 `001`을 유지한다. 이전 이미지 복구도 같은 기준이다. 승인 누락이나 과거 목록 재사용은 보류한다.

현재 GitOps 도구는 승인된 이미지 변경과 해당 서비스의 목록 갱신을 함께 검사한다. 구독 단독 변경과 기존 Pod 정리는 별도 운영 절차가 필요하다. 다른 서비스의 매니페스트와 전체 번호표는 보존한다. 철거 후에도 두 Gateway에서 이전 번호의 지역 요청 410과 별도 중앙 이력 조회 200을 확인한다.

철거 범위에서 공용 RDS, 중앙 서비스·데이터, 타 지역 서비스와 스키마, 동일 기관이 다시 등록한 새 번호의 자원은 제외한다. 인프라가 보존 증빙이나 대상 범위를 확인할 수 없으면 삭제를 보류하고 사유를 회신한다.

### 검증 실패와 조회 전환 원복

**철거 보류**　검증에 실패하면 우선 삭제를 멈추고 원본을 보존한다. 실패한 설정을 복구하고 두 Gateway를 모두 재검증한다. 일시적인 실패만으로 중앙 전환 기록을 무효화하지 않는다.

**전환 취소**　원본 변경 등으로 철거 전에 전환을 되돌려야 할 때는 [D-RNT-163](https://github.com/MoDuTa/backend/blob/2c4172e85b7417dbe24dad88f77c0f38f884544e/docs/rental/Rent_%EA%B8%B0%EB%8A%A5%EB%AA%85%EC%84%B8%EC%84%9C.md#L2741)에 따라 아래 순서를 지킨다. 철거가 끝난 자원을 자동으로 재생성하는 절차는 없다.

1. 지역 원본과 서비스를 사용할 수 있는지 확인한다. Gateway 설정을 먼저 한 대씩 복구하고 두 대 모두 이전 번호의 지역 경로에서 상세 조회가 정상인지 확인한다.
2. 한 대라도 복구되지 않으면 중앙 전환 기록을 유지하고 원복 완료로 판정하지 않는다. 두 대 모두 복구한 뒤에만 지역 Rental 운영 작업이 중앙 Rental의 `API-RNT-54`에 `INVALIDATE`를 보내 검증과 전환 기록을 무효화한다.
3. 원본과 중앙 데이터의 차이를 다시 반영하고 인계 검증을 반복한다. 새로 통과한 검증 차수로 `SWITCH`부터 다시 진행한다.

전환이나 원복 도중 Gateway 설정과 중앙 전환 기록이 어긋나 중앙 Rental이 상세 조회를 [`409 RNT_DETAIL_NOT_SWITCHED`](https://github.com/MoDuTa/backend/blob/2c4172e85b7417dbe24dad88f77c0f38f884544e/docs/rental/Rent_API%EB%AA%85%EC%84%B8%EC%84%9C.md#L1524)로 거절하면 앱은 일시 오류로 보고 “잠시 후 다시”라고 안내한다. 이어서 목록(`API-RNT-24`)을 다시 조회하고 응답의 `detailSource`를 따른다.

## 5. 요청 순서가 바뀌어도 이전 배포를 막는 기준

**합의한 목표**　중단·철거 요청을 먼저 받은 뒤 과거 배포 요청이 도착해도 해당 작업으로 지역 자원을 새로 만들지 않는다. 이미 실행 중이던 작업과 배포 자동화 도구도 철거한 지역을 다시 만들 수 없어야 한다.

**GitOps 쓰기 기준**　배포 A가 유효성 확인을 통과한 뒤 실제 Git 쓰기 전에 철거 T가 설정을 제거할 수 있다. 쓰기 직전 확인만으로는 이 경합을 막을 수 없다. 같은 지자체의 배포 변경과 철거를 실제 쓰기까지 직렬화하거나, 철거로 차단한 뒤에는 이전 작업의 쓰기와 재시도를 거부해야 한다. 직렬화로 T가 대기하면 선행 작업과 그 설정을 정리하기 전에는 철거 완료를 회신하지 않는다.

### 처리 규칙 제안

| 먼저 접수한 유효 요청 | 인프라가 보존할 기록 | 이후 배포 요청 처리 |
|---|---|---|
| 배포 중단 | `tenantId`와 대상 배포 `jobId`의 조합에 중단 기록을 남긴다. 원래 배포 요청이 아직 도착하지 않았어도 기록한다. | 해당 작업을 시작하거나 재개하지 않는다. 별도 재배포는 해당 지역이 철거 대상이 아니며 Tenant가 새로 발급한 현재 작업일 때만 허용한다. |
| 철거 | 철거 작업의 `jobId`와 별도로 기존 `tenantId` 전체에 배포 차단을 기록한다. | 그 번호의 모든 배포를 차단한다. 철거 확인 중·실패·완료 후에도 자동 해제하지 않는다. 같은 기관이 재등록하면 새 지자체 번호로 처리한다. |
| 이미 처리한 동일 요청 | 기존 작업의 진행 상태와 실제 결과를 보존한다. | 실행 중이면 중복 시작하지 않는다. 완료한 작업은 필요한 경우 기존 결과만 회신한다. |

[지자체 번호 정책](https://github.com/MoDuTa/backend/blob/2c4172e85b7417dbe24dad88f77c0f38f884544e/docs/tenant/Tenant_%EA%B8%B0%EB%8A%A5%EB%AA%85%EC%84%B8%EC%84%9C.md#L247)에 따라 기존 번호를 재사용하지 않는다. `jobId`는 작업을 구분하는 문자열이다. 사전순, 전송 시각, 메시지 도착 순서로 최신 작업을 추정하지 않는다. 새 배포가 현재 승인된 작업인지 판단할 수 없다면 실행을 보류한다.

### 중단 작업의 종료와 다시 시작하는 조건

1. `tenantId`와 배포 작업 A를 지정해 중단한다. A의 실행·지연 요청·재시도는 계속 차단한다. 배포 작업 중단과 지자체의 서비스 일시 정지(`PAUSED`)는 별개다. 중단만으로 운영 상태를 바꾸거나 이미 생성한 자원을 삭제하지 않는다. `PAUSED`를 정상 운영이나 철거 완료로 간주하지 않는다.
2. A가 현재 작업이거나 실행 중인 기록이 남아 있으면 양쪽 지역을 확인해야 하는 다른 지역·중앙·웹 배포와 복구도 보류한다. 담당자는 Git 반영 여부, Argo CD 동기화·Job 실행 여부, 생성된 자원과 현재 트래픽을 대조한다. 미실행·일부 실행·완료를 구별해 관측과 보존·정리 결과, 종료 시각과 책임자를 기록한다. 불명확한 경우는 수동 확인한다.
3. A의 쓰기와 실행을 모두 끝내고 종료 기록을 남긴 뒤 Tenant가 새 `jobId` B를 발급한다. A의 중단 기록은 유지한다. B가 독립적으로 확인한 현재 작업이고 `jobId=currentJobId`, `inFlight=[]`, 해당 지역이 `ACTIVE`이며 철거 기록과 미해결 배포 실패가 없을 때 최신 SHA와 쓰기 잠금을 재확인한다. 이때 다른 서비스도 다시 검토할 수 있다. B로 갱신해도 A의 권한은 살아나지 않는다.
4. 철거는 두 Gateway의 중앙 전환과 실제 철거를 확인해 차단 기록을 보존한다. 완료한 지역은 영향 확인에만 포함한다. 남은 지역과 웹 배포, 중앙 소비자 복구에서 철거 지역이 다시 생성되거나 구독되지 않는지 확인한다. [양방향 연속 시험](../scripts/gitops/test_sequences.py)에서는 서울과 대전의 역할을 바꿔 이 순서를 반복한다.

**운영 확인이 필요한 항목**

- [등록 도구](../argocd/README.md#승인-후-최초-기동)의 `register --enable`은 최초 비활성 등록을 확인한 뒤 자동 동기화 검토본을 만든다. 철거 후 기존 번호 재등록이나 재활성화는 지원하지 않는다. 새 번호·대상·소유권·권한·네트워크·경로와 구독을 별도로 심사하고 기존 차단 기록과 충돌하지 않는 별도 변경을 승인한다. 이전 Application, 늦은 요청, 재시도와 자동 동기화가 철거 지역을 재생성하지 못함을 확인한다.
- 중앙 소비자 7종(`billing`, `mileage`, `notification`, `simulator`, `statistics`, `tenant`, `rental-central`)은 대상별 [구독 승인](../argocd/README.md#중앙-소비자-구독-승인) 외에 실행 중 구독의 실제 중지·갱신, 잔여 처리, 재기동 후 미구독을 각각 확인한다. 로컬 도구는 이미 실행 중인 프로세스의 구독을 변경하지 않는다.
- 인프라는 `/etc/moduta/routes/routes.yaml`을 마운트하고 [백엔드 Gateway](https://github.com/MoDuTa/backend/blob/a3aa0f266446d66a0b5e8749b070f10013c4750e/gateway/src/main/resources/application.yaml#L6)는 `classpath:routes.yaml`을 지정한다. 외부 설정의 실제 로딩과 두 Gateway 각각의 두 번호 지역·중앙 응답을 확인하기 전에는 `routesConfirmed`를 활성화하지 않는다.

### 구현 시 확인할 순서

다음은 요청 역전 방지 목표를 달성하기 위한 제안이다. 구체적인 잠금, 저장소, 트랜잭션과 버전 관리 방식, 현재 작업을 확인할 계약은 후속 협의에서 정한다.

1. **접수 기록**　요청 출처와 대상 번호를 검증한다. 인프라가 관리하는 영구 저장소에 중단·철거 기록을 먼저 저장하고 나서 메시지 처리를 완료한다. 지역 전용 스키마를 철거하거나 처리 서버가 재시작돼도 이 기록은 남긴다.
2. **동시 실행 제어**　같은 지자체 번호의 상태 확인과 작업 시작 권한 부여를 하나의 트랜잭션에서 처리한다. 철거 차단, 대상 작업 중단, 중복 실행, 현재 작업 여부를 차례로 확인한다. 대기열에서 꺼낸 작업과 재시도 작업에도 같은 기준을 적용한다.
3. **진행 중인 작업**　중단·철거가 접수되면 다음 변경을 막고 진행 중인 변경 결과를 확인한다. Git 설정을 실제로 반영할 때까지 위 쓰기 기준을 적용한다. 이미 시작한 쓰기나 Argo CD 동기화의 결과가 불명확하면 Git 설정과 실제 자원을 대조한다.
4. **철거 완료 판정**　두 Gateway의 전환과 보존 조건을 최종 확인한다. 이전 작업이 종료되고 지연된 쓰기·재시도·Argo CD 동기화로 지역 자원이 재생성될 수 없을 때만 [철거와 결과 확인](#철거-전-조회-전환과-검증)을 진행한다.
5. **결과 반영**　Tenant는 현재 작업과 일치하는 대기 건에만 결과를 반영한다. 이전 작업의 지연된 성공 회신으로 종료된 지역을 활성화하거나 새 작업의 상태를 덮어쓰지 않는다.

### 인수 시험 예시

아래는 실행 전 시험 기준이다. A·B는 배포 작업, T는 별도의 철거 작업을 뜻한다.

| 시험 | 주어진 상황과 도착 순서 | 기대 결과 |
|---|---|---|
| 01 | 중단 A → 인프라 처리 서버 재시작 → 배포 A | A의 배포 실행 0회. 중단 기록 유지 |
| 02 | 철거 T 접수 → 같은 지역의 배포 A 도착 → 철거 완료 후 A 재수신 | 철거 대기 중과 완료 후 모두 자원 생성 0건 |
| 03 | 배포 A를 유효성 확인 직후, Git 쓰기 전에 멈춘다. 철거 T가 해당 번호를 차단하고 이전 설정을 제거한 뒤 A의 지연 쓰기·재시도와 Argo CD 동기화를 재개한다. | 오래된 A의 설정 재반영 0건, 지역 자원 재생성 0건. 재생성 가능성이 남아 있는 동안 철거 완료 회신 0건. 직렬화로 T가 대기하는 경우에도 선행 작업 정리 전 철거 완료 회신 0건. |
| 04 | 배포 A 완료 → 중단 A | 실제 배포 완료 상태 회신. 별도 철거 요청 전 삭제 0건 |
| 05 | 배포 A 실패 → 장애 조치 → Tenant가 배포 B 요청 → A 재수신 | 철거 차단이 없다면 B만 새로 실행한다. A의 재실행은 0회 |
| 06 | 배포 A 성공 → 결과 통지 실패 → 재전송 | 배포 실행 총 1회. 같은 작업의 결과를 Tenant가 한 번만 반영 |
| 07 | **전환**　두 Gateway 중 한 대만 검증에 성공하고 다른 한 대는 이전 번호의 지역 요청을 계속 전달한다.<br>**원복**　한 대만 지역 상세 조회를 복구한 뒤 나머지 한 대도 복구한다. | **전환**　철거 요청 0건, 삭제 0건. 이미 요청을 받았어도 삭제하지 않는다.<br>**원복**　한 대만 복구되면 `INVALIDATE` 0건. 두 대 모두 지역 상세 조회가 정상임을 확인한 뒤에만 `INVALIDATE`를 허용한다. |
| 08 | 기존 번호 철거 → 같은 기관이 새 번호로 등록 → 기존 번호 배포 재수신 | 기존 번호만 차단한다. 새 번호의 정상 배포와 다른 지역 자원에는 영향이 없다. |

## 6. 후속 협의와 설정 기준

- **중단 메시지와 응답**　기존 배포 번호를 지정하는 별도 요청 방식은 합의됐다. 현재 [요청 명세](https://github.com/MoDuTa/backend/blob/2c4172e85b7417dbe24dad88f77c0f38f884544e/docs/tenant/Tenant_API%EB%AA%85%EC%84%B8%EC%84%9C.md#L2804-L2816)의 작업 종류는 `DEPLOY`·`TEARDOWN`이고 [결과 명세](https://github.com/MoDuTa/backend/blob/2c4172e85b7417dbe24dad88f77c0f38f884544e/docs/tenant/Tenant_API%EB%AA%85%EC%84%B8%EC%84%9C.md#L2840)의 결과는 `COMPLETED`·`FAILED`다. 별도 중단 이벤트의 식별자, 처리 결과와 응답 형식은 Tenant·인프라가 정한다.
- **이전 작업 판정**　현재 배포 작업을 인프라에서 대조하는 방법과 지연·중복 요청의 회신 방식을 두 팀이 정한다. Tenant가 원래 작업 번호와 현재 작업의 일치 여부를 확인해 주는 방식이 한 가지 안이다.
- **NetworkPolicy 시점**　지역 간 직접 통신 차단은 확정됐고 정책 적용 시점은 미정이다. 필수 연결을 정리한 뒤 첫 서울·대전 통합 시험 전에 정책을 적용해 양방향 차단과 정상 중앙 통신을 검증하는 안을 제안한다.
- **지역별 설정**　폴더명 `kubernetes/overlays/seoul/`과 네임스페이스 `region-001`은 용도가 다르다. 서울·대전에 같은 지역 이미지를 쓰되 실제 등록 번호에 따라 배포 설정을 구분한다.

[서비스 배포 목록](service-inventory.md) · [Kustomize 폴더 구조](infra-v3.md#kubernetes-설정) · [인프라 개요](../README.md)

### 근거

- [공통 API 주소](https://github.com/MoDuTa/backend/blob/d990b334dd585fd974c98a34786bb59751ef25c0/docs/%EA%B3%B5%ED%86%B5_API%C2%B7DB%EA%B7%9C%EA%B2%A9.md#L66-L79) · [지역 구독과 경로 변경](https://github.com/MoDuTa/backend/blob/d990b334dd585fd974c98a34786bb59751ef25c0/docs/%EA%B3%B5%ED%86%B5_API%C2%B7DB%EA%B7%9C%EA%B2%A9.md#L259-L263) · [Gateway 검증 결과 인계](https://github.com/MoDuTa/backend/blob/d990b334dd585fd974c98a34786bb59751ef25c0/docs/gateway/Gateway_API%EB%AA%85%EC%84%B8%EC%84%9C.md#L431-L438)
- [접근 제어 협의 항목](https://github.com/MoDuTa/backend/blob/d990b334dd585fd974c98a34786bb59751ef25c0/docs/%EB%B0%B1%EC%97%94%EB%93%9C_%EB%94%94%EB%A0%89%ED%84%B0%EB%A6%AC_%EC%84%A4%EA%B3%84.md#L936-L952) · [배포 요청](https://github.com/MoDuTa/backend/blob/d990b334dd585fd974c98a34786bb59751ef25c0/docs/tenant/Tenant_API%EB%AA%85%EC%84%B8%EC%84%9C.md#L2420-L2436) · [배포 결과](https://github.com/MoDuTa/backend/blob/d990b334dd585fd974c98a34786bb59751ef25c0/docs/tenant/Tenant_API%EB%AA%85%EC%84%B8%EC%84%9C.md#L2840)
- [서비스 배치 원칙](https://github.com/MoDuTa/backend/blob/d990b334dd585fd974c98a34786bb59751ef25c0/AGENTS.md#L46-L51) · [Simulator 내부 호출](https://github.com/MoDuTa/backend/blob/2c4172e85b7417dbe24dad88f77c0f38f884544e/docs/simulator/Simulator_API%EB%AA%85%EC%84%B8%EC%84%9C.md#L1154-L1161) · [지역 배포와 철거 조건](https://github.com/MoDuTa/backend/blob/2c4172e85b7417dbe24dad88f77c0f38f884544e/docs/tenant/Tenant_%EA%B8%B0%EB%8A%A5%EB%AA%85%EC%84%B8%EC%84%9C.md#L1961-L1963)
- [요청의 작업 종류](https://github.com/MoDuTa/backend/blob/2c4172e85b7417dbe24dad88f77c0f38f884544e/docs/tenant/Tenant_API%EB%AA%85%EC%84%B8%EC%84%9C.md#L2804-L2816) · [결과 재전송](https://github.com/MoDuTa/backend/blob/2c4172e85b7417dbe24dad88f77c0f38f884544e/docs/tenant/Tenant_API%EB%AA%85%EC%84%B8%EC%84%9C.md#L2840) · [회신 전 협의 목록](https://github.com/MoDuTa/backend/blob/2c4172e85b7417dbe24dad88f77c0f38f884544e/docs/tenant/Tenant_API%EB%AA%85%EC%84%B8%EC%84%9C.md#L2903)
