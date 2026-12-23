# 모두타 서비스 배포 목록

**WBS 1.2.1.1 · 2026-12-23 백엔드·Tenant 담당 회신 반영 · v3 · 인프라 취합 나유성**

**백엔드 이미지 19종을 26개 배포 단위로 관리한다.** 중앙 12종은 공용으로 두고, 지역 7종은 서울과 대전에서 각각 실행한다. Pod 복제본 수와 노드 수는 따로 산정한다. 관리자 웹, 모바일 앱, AI 추론 서버와 공통 라이브러리는 이 집계에서 제외한다.

인프라팀은 배포 설정과 연결 시험을 맡고, 서비스 담당자는 각 모듈의 동작과 연동 결과를 확인한다. 아래 표는 배포 설계와 통합 시험 기준이다. 실제 배포 결과는 시험 기록에서 관리한다.

## 중앙 공용 12종

네임스페이스는 `central`이다. 서비스마다 한 배포 단위로 관리하며 서울과 대전이 함께 이용한다.

| 빌드 모듈 | K8s Service | WBS 구현 담당 | WBS 번호 | 검증할 동작 |
|---|---|---|---|---|
| `gateway` | `gateway` | 문한일 | 2.6.2 | 인증·권한 확인, 중앙·지역 경로 선택 |
| `account` | `account` | 문한일 | 2.1.2 | 회원 로그인, 관리자 발급과 소속 확인 |
| `tenant` | `tenant` | 문한일 | 2.1.1 | 지자체 등록, 배포 요청과 결과 대조 |
| `policy` | `policy` | 문한일 | 2.1.3 | 기본 정책과 이용권 상품 준비 |
| `notification` | `notification` | 문한일 | 2.1.4 | 알림 저장과 전송, 푸시 채널 확인 |
| `billing` | `billing` | 최규성 | 2.4.2 | 이용권·대여 자격·요금·미납 처리 |
| `payment` | `payment` | 최규성 | 2.4.1 | 결제 상태와 승인·취소 처리, 모의 PG 호출 |
| `settlement` | `settlement` | 최규성 | 2.4.3 | 결제·환불 결과 집계 |
| `mileage` | `mileage` | 윤창일 | 2.5.3 | 반납 적립, 결제 예약 확정·해제 |
| `statistics` | `statistics` | 한예림 | 2.5.4 | 지자체 등록과 대여 종료 집계 |
| `simulator` | `simulator` | 최규성 | 4.2.1·4.2.2 | 가상 단말·비콘과 PG 응답 제공 |
| `rental-central` | `rental` | 최규성 | 2.3 | 전국 중복 대여 방지, 이용 내역 보관 |

## 지역별 7종

예시 네임스페이스는 서울 `region-001`, 대전 `region-002`다. 두 지역은 모듈별로 같은 이미지를 재사용한다. 지자체마다 네임스페이스, 지자체 번호, 데이터 접근 권한과 설정을 분리한다. 두 지역의 배포 버전은 독립적으로 관리할 수 있다.

| 빌드 모듈 | K8s Service | WBS 구현 담당 | WBS 번호 | 검증할 동작 |
|---|---|---|---|---|
| `rental-regional` | `rental` | 최규성 | 2.3 | 대여·반납 판정, 단말 수신, 요금·재고 이벤트 |
| `station` | `station` | 최환우 | 2.2.1 | 대여소·비콘 등록과 재고 반영 |
| `bike` | `bike` | 최환우 | 2.2.2 | 자전거 자산·단말 연결 관리 |
| `integration` | `integration` | 최환우 | 2.2.3·2.2.4 | 지자체별 자산·회원 자료 검증 및 이관 |
| `field-ops` | `field-ops` | 한예림 | 2.5.1 | 기사 작업과 자전거 재배치 처리 |
| `report` | `report` | 윤창일 | 2.5.2 | 신고 접수와 처리 이력 관리 |
| `prediction` | `prediction` | 최규성 | 2.6.3 | 지역별 예측 입력과 AI 추론 서버 연동 |

**12월 23일 담당 확정**　현장 작업·통계는 한예림, 신고·마일리지는 윤창일이 맡는다. 백엔드 저장소의 기존 담당표와 다른 이 네 모듈은 WBS와 12월 23일 담당자 회신을 기준으로 한다.

## 통합 시험에서 실제로 실행할 범위

실물 단말·비콘과 외부 PG 연동은 중앙 `simulator` 한 서비스로 대체한다. 대여·반납·청구·결제는 해당 업무 서비스에서 직접 처리한다. Gateway와 simulator는 모두 중앙 공용 12종에 포함된다.

- **내부 단말 메시지**　simulator가 클러스터 내부에서 `gateway.central:8080`의 `/device/rental/bikes/{bikeNo}/events` 또는 `/device/rental/bikes/{bikeNo}/status-reports`를 호출한다. Gateway는 자전거 번호 앞 세 자리로 해당 지역 rental을 선택한다.
- **외부 단말 요청**　실물 단말 도입 전까지 CloudFront의 WAF에서 `/api/device/*`를 차단할 계획이다. WAF는 아직 구축 전이다. 적용 후 외부 차단과 내부 전달을 각각 검증한다.

| 시나리오 | 실제 처리할 구간 | 모의 처리와 확인할 결과 |
|---|---|---|
| 지자체 개통 | tenant 등록 → 인프라 배포·연결 확인 → tenant 결과 대조 → account 발급·정책·자산 준비 → 활성화 점검 | 로컬에서는 배포 결과를 테스트 이벤트로 넣을 수 있다. 실제 개통은 지역 서비스와 두 Gateway의 경로 검증 후 판단한다. |
| 대여 | 지역 rental이 중앙 rental의 전국 중복 대여 확인과 billing의 자격 확인을 거쳐 대여 처리 | 가상 단말로 잠금 해제를 재현한다. 이미 대여 중인 사용자의 추가 대여가 차단되는지 확인한다. |
| 반납 | 지역 rental이 반납을 판정하고 재고·요금·이력에 반영할 이벤트를 발행 | 가상 단말과 비콘으로 반납을 재현한다. 재고와 적립이 중복 반영되지 않는지 확인한다. |
| 결제 | billing과 payment가 주문·승인 결과를 처리하고 settlement 등이 결과를 반영 | PG 승인·거절·무응답은 simulator에서 재현한다. 실제 카드 청구 없이 결제 상태와 이용권 발급 결과를 확인한다. |

## 핵심 이벤트의 발행·수신 담당

발행 측은 이벤트 생성과 발송을 확인한다. 수신 측은 저장 결과와 중복 방지를 확인한다. 인프라팀은 전달 경로와 누락·지연 여부를 확인한다. 번호별 계약은 아래 백엔드 명세를 따른다.

| 시점 | 이벤트 | 발행 → 수신 |
|---|---|---|
| 지자체 생성 | `EV-TNT-01` | tenant → policy, statistics |
| 배포·철거 요청 | `EV-TNT-06` | tenant → 인프라 |
| 배포·철거 결과 | `EV-INF-01` | 인프라 → tenant |
| 대여 확정 | `EV-RNT-01` | 지역 rental → billing, 지역 prediction |
| 대여소 재고 변경 | `EV-RNT-05` | 지역 rental → 지역 station, 지역 prediction |
| 대여 종료 | `EV-RNT-03` | 지역 rental → mileage, statistics, 중앙 rental, 지역 prediction |
| 대여 선점 해제 | `EV-RNT-11` | 지역 rental → 중앙 rental |
| 요금 확정·정정 | `EV-RNT-02` | 지역 rental → billing, 중앙 rental |
| 요금 처리 결과 | `EV-BIL-01` | billing → 지역 rental, 중앙 rental |
| 결제 종료 | `EV-PAY-01` | payment → billing, mileage, settlement |

## 배포 단위별 공통 확인 사항

- 이미지 이름은 백엔드 설계의 `moduta/{모듈명}`을 기준으로 삼는다. 실제 ECR 키와 발행 대상은 [별도 승인표](../terraform/environments/demo/github-ecr-approvals/outputs.tf)에서 관리한다. 모듈 목록 자체로 발행 권한이 부여되지는 않는다. [발행 권한 설계](https://github.com/MoDuTa/infra/pull/18)를 참고한다. `rental-central`과 `rental-regional`은 서로 다른 이미지다. 두 Kubernetes Service 이름은 모두 `rental`이며 네임스페이스로 구분한다.
- 배포 포트는 백엔드 Service와 컨테이너 모두 `8080`이다. 기동·생존은 `/actuator/health/liveness`, 준비는 `/actuator/health/readiness`로 확인한다. DB·Kafka 연동은 업무 시나리오에서 별도로 검증한다.
- 개통 시 인프라팀은 지역 7종의 정상 실행과 DB 연결, Gateway 두 인스턴스의 지역별 경로를 확인한다. 결과는 현재 작업 번호에 맞춰 tenant에 전달한다.

## 합의 기록

| 구분 | 2026-12-23 백엔드팀 회신 내용 |
|---|---|
| 배포 대상과 구현 담당 | 19종 전부 배포, 두 지자체 기준 26개 배포 단위. 담당자 4건은 WBS와 일치한다. |
| 실물·외부 연동 | 중앙 simulator에서 단말·비콘·PG 역할을 맡는다. |
| 신규 지역 배포 | tenant가 `EV-TNT-06`을 발행한다. 인프라팀이 배포하고 검증한 뒤 `EV-INF-01`로 회신한다. |
| 철거 | 보존·이관 검증 후 [중앙 Rental 기록 → 두 Gateway 순차 전환·검증](deployment-decision.md#철거-전-조회-전환과-검증)을 마치면 Tenant가 철거를 요청한다. 인프라는 최종 확인 후 해당 번호의 지역 서비스와 전용 스키마만 철거하고 회신한다. [원복](deployment-decision.md#검증-실패와-조회-전환-원복) 시 두 Gateway를 먼저 복구한다. |
| 중단 | Tenant가 기존 `tenantId`와 배포 `jobId`를 지정해 별도로 요청한다. 이미 끝난 배포는 실제 상태를 회신한 뒤 후속 철거 절차를 따른다. |
| 재배포·재전송 | 장애 조치 후 실제 재배포는 Tenant가 새 `jobId`로 요청한다. 결과 통지만 실패하면 인프라가 기존 `jobId`로 결과만 재전송한다. |
| 지연 요청 | 중단 또는 철거가 먼저 접수된 뒤 과거 배포 요청이 도착해도 다시 배포하지 않는다. 작업별 중단과 지자체 번호별 철거를 구분하는 처리안은 [배포 방식 결정 기록 5절](deployment-decision.md#5-요청-순서가-바뀌어도-이전-배포를-막는-기준)에 정리했다. |
| 후속 협의 | 중단 요청·응답 형식, 현재 배포 작업 대조 방법, NetworkPolicy 적용 시점을 확인한다. |

[배포 방식 결정 기록](deployment-decision.md) · [배포 폴더 구조](infra-v3.md#kubernetes-설정) · [인프라 개요](../README.md)

### 근거

- [빌드 모듈](https://github.com/MoDuTa/backend/blob/d990b334dd585fd974c98a34786bb59751ef25c0/settings.gradle.kts#L31-L57) · [서비스 배치](https://github.com/MoDuTa/backend/blob/d990b334dd585fd974c98a34786bb59751ef25c0/docs/%EB%B0%B1%EC%97%94%EB%93%9C_%EB%94%94%EB%A0%89%ED%84%B0%EB%A6%AC_%EC%84%A4%EA%B3%84.md#L87-L114) · [상태 확인](https://github.com/MoDuTa/backend/blob/d990b334dd585fd974c98a34786bb59751ef25c0/docs/%EB%B0%B1%EC%97%94%EB%93%9C_%EB%94%94%EB%A0%89%ED%84%B0%EB%A6%AC_%EC%84%A4%EA%B3%84.md#L956-L964)
- [이벤트 표](https://github.com/MoDuTa/backend/blob/d990b334dd585fd974c98a34786bb59751ef25c0/docs/%EA%B3%B5%ED%86%B5_%EC%84%A4%EA%B3%84%EB%AC%B8%EC%84%9C.md#L321-L369) · [단말·비콘·PG](https://github.com/MoDuTa/backend/blob/d990b334dd585fd974c98a34786bb59751ef25c0/docs/simulator/Simulator_API%EB%AA%85%EC%84%B8%EC%84%9C.md#L361-L381) · [내부 단말 경로](https://github.com/MoDuTa/backend/blob/2c4172e85b7417dbe24dad88f77c0f38f884544e/docs/simulator/Simulator_API%EB%AA%85%EC%84%B8%EC%84%9C.md#L1154-L1161)
- [지역 배포 검증 D-TNT-33](https://github.com/MoDuTa/backend/blob/2c4172e85b7417dbe24dad88f77c0f38f884544e/docs/tenant/Tenant_%EA%B8%B0%EB%8A%A5%EB%AA%85%EC%84%B8%EC%84%9C.md#L1961)
