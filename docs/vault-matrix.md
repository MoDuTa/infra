# 서비스별 공급 대조표

생성 기준은 [카탈로그](../scripts/gitops/catalog.py)와 [공급 정의](../scripts/gitops/vault_contract.py)다. 저장소 루트에서 `python3 scripts/gitops/vault_contract.py matrix`로 재현한다. 모든 행은 승인 전 후보이며 [소비 규격](vault-compatibility.md)과 [전환 절차](vault.md)를 함께 확인한다.

## 배포 단위와 권한

기존 실행 SA는 유지한다. VSO 전용 SA는 업무, Flyway 순서다. 역할과 읽기 정책 이름은 각각 `{네임스페이스}-{VSO 전용 SA}`다. 기존 Secret은 runtime, hashes, DB, Flyway 순이다. 선택 키는 전부 없으며 추가 키는 별도 심사한다.

| 서비스 | 네임스페이스 | 배포 단위 | 기존 실행 SA | VSO 전용 SA | 기존 Secret | 미확정 항목 | 호환성 |
|---|---|---|---|---|---|---|---|
| gateway | central | central/gateway | gateway-app | vso-gateway-app | gateway-runtime, gateway-hashes | 요청 한도·해시 소비 | 참조 전환 대기 |
| account | central | central/account | account-app, account-flyway | vso-account-app, vso-account-flyway | account-runtime, account-hashes, account-app, account-flyway | 공동 서명·JWT·개인정보·검색·대조·복구·소셜, Kafka 인증 키 | 참조 전환 대기 |
| tenant | central | central/tenant | tenant-app, tenant-flyway | vso-tenant-app, vso-tenant-flyway | tenant-runtime, tenant-hashes, tenant-app, tenant-flyway | Kafka 인증 키 | 참조 전환 대기 |
| policy | central | central/policy | policy-app, policy-flyway | vso-policy-app, vso-policy-flyway | policy-runtime, policy-hashes, policy-app, policy-flyway | 증빙, Kafka 인증 키 | 참조 전환 대기 |
| notification | central | central/notification | notification-app, notification-flyway | vso-notification-app, vso-notification-flyway | notification-runtime, notification-hashes, notification-app, notification-flyway | 푸시·외부 키, Kafka 인증 키 | 참조 전환 대기 |
| billing | central | central/billing | billing-app, billing-flyway | vso-billing-app, vso-billing-flyway | billing-runtime, billing-hashes, billing-app, billing-flyway | 공동 서명, Kafka 인증 키 | 참조 전환 대기 |
| payment | central | central/payment | payment-app, payment-flyway | vso-payment-app, vso-payment-flyway | payment-runtime, payment-hashes, payment-app, payment-flyway | Kafka 인증 키 | 참조 전환 대기 |
| settlement | central | central/settlement | settlement-app, settlement-flyway | vso-settlement-app, vso-settlement-flyway | settlement-runtime, settlement-hashes, settlement-app, settlement-flyway | Kafka 인증 키 | 참조 전환 대기 |
| mileage | central | central/mileage | mileage-app, mileage-flyway | vso-mileage-app, vso-mileage-flyway | mileage-runtime, mileage-hashes, mileage-app, mileage-flyway | Kafka 인증 키 | 참조 전환 대기 |
| statistics | central | central/statistics | statistics-app, statistics-flyway | vso-statistics-app, vso-statistics-flyway | statistics-runtime, statistics-hashes, statistics-app, statistics-flyway | 고정 솔트, Kafka 인증 키 | 참조 전환 대기 |
| simulator | central | central/simulator | simulator-app, simulator-flyway | vso-simulator-app, vso-simulator-flyway | simulator-runtime, simulator-hashes, simulator-app, simulator-flyway | Kafka 인증 키 | 참조 전환 대기 |
| rental | central | central/rental-central | rental-app, rental-flyway | vso-rental-app, vso-rental-flyway | rental-runtime, rental-hashes, rental-app, rental-flyway | Kafka 인증 키 | 참조 전환 대기 |
| admin-web | central | central/admin-web | admin-web-app | 없음 | 없음 | 세션·Redis | 공급 보류 |
| rental | region-001 | seoul/rental-regional | rental-app, rental-flyway | vso-rental-app, vso-rental-flyway | rental-runtime, rental-hashes, rental-app, rental-flyway | 서명·봉인·세션, Kafka 인증 키 | 참조 전환 대기 |
| station | region-001 | seoul/station | station-app, station-flyway | vso-station-app, vso-station-flyway | station-runtime, station-hashes, station-app, station-flyway | Kafka 인증 키 | 참조 전환 대기 |
| bike | region-001 | seoul/bike | bike-app, bike-flyway | vso-bike-app, vso-bike-flyway | bike-runtime, bike-hashes, bike-app, bike-flyway | Kafka 인증 키 | 참조 전환 대기 |
| integration | region-001 | seoul/integration | integration-app, integration-flyway | vso-integration-app, vso-integration-flyway | integration-runtime, integration-hashes, integration-app, integration-flyway | Redis 사용 구현, Kafka 인증 키 | 참조 전환 대기 |
| field-ops | region-001 | seoul/field-ops | field-ops-app, field-ops-flyway | vso-field-ops-app, vso-field-ops-flyway | field-ops-runtime, field-ops-hashes, field-ops-app, field-ops-flyway | Kafka 인증 키 | 참조 전환 대기 |
| report | region-001 | seoul/report | report-app, report-flyway | vso-report-app, vso-report-flyway | report-runtime, report-hashes, report-app, report-flyway | Kafka 인증 키 | 참조 전환 대기 |
| prediction | region-001 | seoul/prediction | prediction-app, prediction-flyway | vso-prediction-app, vso-prediction-flyway | prediction-runtime, prediction-hashes, prediction-app, prediction-flyway | AI 전용 인증, Kafka 인증 키 | 참조 전환 대기 |
| rental | region-002 | daejeon/rental-regional | rental-app, rental-flyway | vso-rental-app, vso-rental-flyway | rental-runtime, rental-hashes, rental-app, rental-flyway | 서명·봉인·세션, Kafka 인증 키 | 참조 전환 대기 |
| station | region-002 | daejeon/station | station-app, station-flyway | vso-station-app, vso-station-flyway | station-runtime, station-hashes, station-app, station-flyway | Kafka 인증 키 | 참조 전환 대기 |
| bike | region-002 | daejeon/bike | bike-app, bike-flyway | vso-bike-app, vso-bike-flyway | bike-runtime, bike-hashes, bike-app, bike-flyway | Kafka 인증 키 | 참조 전환 대기 |
| integration | region-002 | daejeon/integration | integration-app, integration-flyway | vso-integration-app, vso-integration-flyway | integration-runtime, integration-hashes, integration-app, integration-flyway | Redis 사용 구현, Kafka 인증 키 | 참조 전환 대기 |
| field-ops | region-002 | daejeon/field-ops | field-ops-app, field-ops-flyway | vso-field-ops-app, vso-field-ops-flyway | field-ops-runtime, field-ops-hashes, field-ops-app, field-ops-flyway | Kafka 인증 키 | 참조 전환 대기 |
| report | region-002 | daejeon/report | report-app, report-flyway | vso-report-app, vso-report-flyway | report-runtime, report-hashes, report-app, report-flyway | Kafka 인증 키 | 참조 전환 대기 |
| prediction | region-002 | daejeon/prediction | prediction-app, prediction-flyway | vso-prediction-app, vso-prediction-flyway | prediction-runtime, prediction-hashes, prediction-app, prediction-flyway | AI 전용 인증, Kafka 인증 키 | 참조 전환 대기 |

## KV v2와 소비 방식

공급은 VSO 5분 주기 후보이며 재시작은 별도 승인한다. 해시의 필수 키는 아래 주소 전부다. DB URL과 공개 CA는 ConfigMap, DB 사용자명은 백엔드가 계산한다.

account.central, bike.region-001, bike.region-002, billing.central, field-ops.region-001, field-ops.region-002, gateway.central, integration.region-001, integration.region-002, mileage.central, notification.central, payment.central, policy.central, prediction.region-001, prediction.region-002, rental.central, rental.region-001, rental.region-002, report.region-001, report.region-002, settlement.central, simulator.central, station.region-001, station.region-002, statistics.central, tenant.central

| 배포 단위 | 백엔드 Secret | Vault 경로 | 필수 키 | 실제 소비 후보 | 갱신과 재시작 |
|---|---|---|---|---|---|
| central/gateway | gateway-secrets | moduta/demo/gateway.central | MODUTA_INTERNAL_TOKEN, SPRING_DATA_REDIS_PASSWORD | 개별 환경변수 | 승인 후 순차 교체 |
| central/gateway | gateway-token-hashes | moduta/demo/internal-token-hashes | 주소 목록 | 읽기 전용 디렉터리 | 재독 검증, 재시작 없음 |
| central/account | account-secrets | moduta/demo/account.central | MODUTA_INTERNAL_TOKEN, SPRING_DATASOURCE_PASSWORD, SPRING_DATA_REDIS_PASSWORD | 개별 환경변수 | 승인 후 순차 교체 |
| central/account | account-token-hashes | moduta/demo/internal-token-hashes | 주소 목록 | 읽기 전용 디렉터리 | 재독 검증, 재시작 없음 |
| central/account | account-flyway | moduta/demo/flyway/account.central | SPRING_FLYWAY_PASSWORD | 전용 Job 환경변수 | 다음 승인 Job만 |
| central/account | account-external | moduta/demo/external/account.central | MODUTA_ACCOUNT_OCTOMO_API_KEY | 개별 환경변수 | 승인 후 순차 교체 |
| central/tenant | tenant-secrets | moduta/demo/tenant.central | MODUTA_INTERNAL_TOKEN, SPRING_DATASOURCE_PASSWORD, SPRING_DATA_REDIS_PASSWORD | 개별 환경변수 | 승인 후 순차 교체 |
| central/tenant | tenant-token-hashes | moduta/demo/internal-token-hashes | 주소 목록 | 읽기 전용 디렉터리 | 재독 검증, 재시작 없음 |
| central/tenant | tenant-flyway | moduta/demo/flyway/tenant.central | SPRING_FLYWAY_PASSWORD | 전용 Job 환경변수 | 다음 승인 Job만 |
| central/policy | policy-secrets | moduta/demo/policy.central | MODUTA_INTERNAL_TOKEN, SPRING_DATASOURCE_PASSWORD, SPRING_DATA_REDIS_PASSWORD | 개별 환경변수 | 승인 후 순차 교체 |
| central/policy | policy-token-hashes | moduta/demo/internal-token-hashes | 주소 목록 | 읽기 전용 디렉터리 | 재독 검증, 재시작 없음 |
| central/policy | policy-flyway | moduta/demo/flyway/policy.central | SPRING_FLYWAY_PASSWORD | 전용 Job 환경변수 | 다음 승인 Job만 |
| central/notification | notification-secrets | moduta/demo/notification.central | MODUTA_INTERNAL_TOKEN, SPRING_DATASOURCE_PASSWORD | 개별 환경변수 | 승인 후 순차 교체 |
| central/notification | notification-token-hashes | moduta/demo/internal-token-hashes | 주소 목록 | 읽기 전용 디렉터리 | 재독 검증, 재시작 없음 |
| central/notification | notification-flyway | moduta/demo/flyway/notification.central | SPRING_FLYWAY_PASSWORD | 전용 Job 환경변수 | 다음 승인 Job만 |
| central/billing | billing-secrets | moduta/demo/billing.central | MODUTA_INTERNAL_TOKEN, SPRING_DATASOURCE_PASSWORD | 개별 환경변수 | 승인 후 순차 교체 |
| central/billing | billing-token-hashes | moduta/demo/internal-token-hashes | 주소 목록 | 읽기 전용 디렉터리 | 재독 검증, 재시작 없음 |
| central/billing | billing-flyway | moduta/demo/flyway/billing.central | SPRING_FLYWAY_PASSWORD | 전용 Job 환경변수 | 다음 승인 Job만 |
| central/payment | payment-secrets | moduta/demo/payment.central | MODUTA_INTERNAL_TOKEN, SPRING_DATASOURCE_PASSWORD | 개별 환경변수 | 승인 후 순차 교체 |
| central/payment | payment-token-hashes | moduta/demo/internal-token-hashes | 주소 목록 | 읽기 전용 디렉터리 | 재독 검증, 재시작 없음 |
| central/payment | payment-flyway | moduta/demo/flyway/payment.central | SPRING_FLYWAY_PASSWORD | 전용 Job 환경변수 | 다음 승인 Job만 |
| central/settlement | settlement-secrets | moduta/demo/settlement.central | MODUTA_INTERNAL_TOKEN, SPRING_DATASOURCE_PASSWORD | 개별 환경변수 | 승인 후 순차 교체 |
| central/settlement | settlement-token-hashes | moduta/demo/internal-token-hashes | 주소 목록 | 읽기 전용 디렉터리 | 재독 검증, 재시작 없음 |
| central/settlement | settlement-flyway | moduta/demo/flyway/settlement.central | SPRING_FLYWAY_PASSWORD | 전용 Job 환경변수 | 다음 승인 Job만 |
| central/mileage | mileage-secrets | moduta/demo/mileage.central | MODUTA_INTERNAL_TOKEN, SPRING_DATASOURCE_PASSWORD | 개별 환경변수 | 승인 후 순차 교체 |
| central/mileage | mileage-token-hashes | moduta/demo/internal-token-hashes | 주소 목록 | 읽기 전용 디렉터리 | 재독 검증, 재시작 없음 |
| central/mileage | mileage-flyway | moduta/demo/flyway/mileage.central | SPRING_FLYWAY_PASSWORD | 전용 Job 환경변수 | 다음 승인 Job만 |
| central/statistics | statistics-secrets | moduta/demo/statistics.central | MODUTA_INTERNAL_TOKEN, SPRING_DATASOURCE_PASSWORD | 개별 환경변수 | 승인 후 순차 교체 |
| central/statistics | statistics-token-hashes | moduta/demo/internal-token-hashes | 주소 목록 | 읽기 전용 디렉터리 | 재독 검증, 재시작 없음 |
| central/statistics | statistics-flyway | moduta/demo/flyway/statistics.central | SPRING_FLYWAY_PASSWORD | 전용 Job 환경변수 | 다음 승인 Job만 |
| central/simulator | simulator-secrets | moduta/demo/simulator.central | MODUTA_INTERNAL_TOKEN, SPRING_DATASOURCE_PASSWORD, MODUTA_SIMULATOR_ENCRYPTION_KEYS_V1 | 개별 환경변수 | 승인 후 순차 교체 |
| central/simulator | simulator-token-hashes | moduta/demo/internal-token-hashes | 주소 목록 | 읽기 전용 디렉터리 | 재독 검증, 재시작 없음 |
| central/simulator | simulator-flyway | moduta/demo/flyway/simulator.central | SPRING_FLYWAY_PASSWORD | 전용 Job 환경변수 | 다음 승인 Job만 |
| central/rental-central | rental-secrets | moduta/demo/rental.central | MODUTA_INTERNAL_TOKEN, SPRING_DATASOURCE_PASSWORD | 개별 환경변수 | 승인 후 순차 교체 |
| central/rental-central | rental-token-hashes | moduta/demo/internal-token-hashes | 주소 목록 | 읽기 전용 디렉터리 | 재독 검증, 재시작 없음 |
| central/rental-central | rental-flyway | moduta/demo/flyway/rental.central | SPRING_FLYWAY_PASSWORD | 전용 Job 환경변수 | 다음 승인 Job만 |
| seoul/rental-regional | rental-secrets | moduta/demo/rental.region-001 | MODUTA_INTERNAL_TOKEN, SPRING_DATASOURCE_PASSWORD | 개별 환경변수 | 승인 후 순차 교체 |
| seoul/rental-regional | rental-token-hashes | moduta/demo/internal-token-hashes | 주소 목록 | 읽기 전용 디렉터리 | 재독 검증, 재시작 없음 |
| seoul/rental-regional | rental-flyway | moduta/demo/flyway/rental.region-001 | SPRING_FLYWAY_PASSWORD | 전용 Job 환경변수 | 다음 승인 Job만 |
| seoul/station | station-secrets | moduta/demo/station.region-001 | MODUTA_INTERNAL_TOKEN, SPRING_DATASOURCE_PASSWORD, SPRING_DATA_REDIS_PASSWORD | 개별 환경변수 | 승인 후 순차 교체 |
| seoul/station | station-token-hashes | moduta/demo/internal-token-hashes | 주소 목록 | 읽기 전용 디렉터리 | 재독 검증, 재시작 없음 |
| seoul/station | station-flyway | moduta/demo/flyway/station.region-001 | SPRING_FLYWAY_PASSWORD | 전용 Job 환경변수 | 다음 승인 Job만 |
| seoul/bike | bike-secrets | moduta/demo/bike.region-001 | MODUTA_INTERNAL_TOKEN, SPRING_DATASOURCE_PASSWORD | 개별 환경변수 | 승인 후 순차 교체 |
| seoul/bike | bike-token-hashes | moduta/demo/internal-token-hashes | 주소 목록 | 읽기 전용 디렉터리 | 재독 검증, 재시작 없음 |
| seoul/bike | bike-flyway | moduta/demo/flyway/bike.region-001 | SPRING_FLYWAY_PASSWORD | 전용 Job 환경변수 | 다음 승인 Job만 |
| seoul/integration | integration-secrets | moduta/demo/integration.region-001 | MODUTA_INTERNAL_TOKEN, SPRING_DATASOURCE_PASSWORD, SPRING_DATA_REDIS_PASSWORD | 개별 환경변수 | 승인 후 순차 교체 |
| seoul/integration | integration-token-hashes | moduta/demo/internal-token-hashes | 주소 목록 | 읽기 전용 디렉터리 | 재독 검증, 재시작 없음 |
| seoul/integration | integration-flyway | moduta/demo/flyway/integration.region-001 | SPRING_FLYWAY_PASSWORD | 전용 Job 환경변수 | 다음 승인 Job만 |
| seoul/field-ops | field-ops-secrets | moduta/demo/field-ops.region-001 | MODUTA_INTERNAL_TOKEN, SPRING_DATASOURCE_PASSWORD | 개별 환경변수 | 승인 후 순차 교체 |
| seoul/field-ops | field-ops-token-hashes | moduta/demo/internal-token-hashes | 주소 목록 | 읽기 전용 디렉터리 | 재독 검증, 재시작 없음 |
| seoul/field-ops | field-ops-flyway | moduta/demo/flyway/field-ops.region-001 | SPRING_FLYWAY_PASSWORD | 전용 Job 환경변수 | 다음 승인 Job만 |
| seoul/report | report-secrets | moduta/demo/report.region-001 | MODUTA_INTERNAL_TOKEN, SPRING_DATASOURCE_PASSWORD | 개별 환경변수 | 승인 후 순차 교체 |
| seoul/report | report-token-hashes | moduta/demo/internal-token-hashes | 주소 목록 | 읽기 전용 디렉터리 | 재독 검증, 재시작 없음 |
| seoul/report | report-flyway | moduta/demo/flyway/report.region-001 | SPRING_FLYWAY_PASSWORD | 전용 Job 환경변수 | 다음 승인 Job만 |
| seoul/prediction | prediction-secrets | moduta/demo/prediction.region-001 | MODUTA_INTERNAL_TOKEN, SPRING_DATASOURCE_PASSWORD | 개별 환경변수 | 승인 후 순차 교체 |
| seoul/prediction | prediction-token-hashes | moduta/demo/internal-token-hashes | 주소 목록 | 읽기 전용 디렉터리 | 재독 검증, 재시작 없음 |
| seoul/prediction | prediction-flyway | moduta/demo/flyway/prediction.region-001 | SPRING_FLYWAY_PASSWORD | 전용 Job 환경변수 | 다음 승인 Job만 |
| daejeon/rental-regional | rental-secrets | moduta/demo/rental.region-002 | MODUTA_INTERNAL_TOKEN, SPRING_DATASOURCE_PASSWORD | 개별 환경변수 | 승인 후 순차 교체 |
| daejeon/rental-regional | rental-token-hashes | moduta/demo/internal-token-hashes | 주소 목록 | 읽기 전용 디렉터리 | 재독 검증, 재시작 없음 |
| daejeon/rental-regional | rental-flyway | moduta/demo/flyway/rental.region-002 | SPRING_FLYWAY_PASSWORD | 전용 Job 환경변수 | 다음 승인 Job만 |
| daejeon/station | station-secrets | moduta/demo/station.region-002 | MODUTA_INTERNAL_TOKEN, SPRING_DATASOURCE_PASSWORD, SPRING_DATA_REDIS_PASSWORD | 개별 환경변수 | 승인 후 순차 교체 |
| daejeon/station | station-token-hashes | moduta/demo/internal-token-hashes | 주소 목록 | 읽기 전용 디렉터리 | 재독 검증, 재시작 없음 |
| daejeon/station | station-flyway | moduta/demo/flyway/station.region-002 | SPRING_FLYWAY_PASSWORD | 전용 Job 환경변수 | 다음 승인 Job만 |
| daejeon/bike | bike-secrets | moduta/demo/bike.region-002 | MODUTA_INTERNAL_TOKEN, SPRING_DATASOURCE_PASSWORD | 개별 환경변수 | 승인 후 순차 교체 |
| daejeon/bike | bike-token-hashes | moduta/demo/internal-token-hashes | 주소 목록 | 읽기 전용 디렉터리 | 재독 검증, 재시작 없음 |
| daejeon/bike | bike-flyway | moduta/demo/flyway/bike.region-002 | SPRING_FLYWAY_PASSWORD | 전용 Job 환경변수 | 다음 승인 Job만 |
| daejeon/integration | integration-secrets | moduta/demo/integration.region-002 | MODUTA_INTERNAL_TOKEN, SPRING_DATASOURCE_PASSWORD, SPRING_DATA_REDIS_PASSWORD | 개별 환경변수 | 승인 후 순차 교체 |
| daejeon/integration | integration-token-hashes | moduta/demo/internal-token-hashes | 주소 목록 | 읽기 전용 디렉터리 | 재독 검증, 재시작 없음 |
| daejeon/integration | integration-flyway | moduta/demo/flyway/integration.region-002 | SPRING_FLYWAY_PASSWORD | 전용 Job 환경변수 | 다음 승인 Job만 |
| daejeon/field-ops | field-ops-secrets | moduta/demo/field-ops.region-002 | MODUTA_INTERNAL_TOKEN, SPRING_DATASOURCE_PASSWORD | 개별 환경변수 | 승인 후 순차 교체 |
| daejeon/field-ops | field-ops-token-hashes | moduta/demo/internal-token-hashes | 주소 목록 | 읽기 전용 디렉터리 | 재독 검증, 재시작 없음 |
| daejeon/field-ops | field-ops-flyway | moduta/demo/flyway/field-ops.region-002 | SPRING_FLYWAY_PASSWORD | 전용 Job 환경변수 | 다음 승인 Job만 |
| daejeon/report | report-secrets | moduta/demo/report.region-002 | MODUTA_INTERNAL_TOKEN, SPRING_DATASOURCE_PASSWORD | 개별 환경변수 | 승인 후 순차 교체 |
| daejeon/report | report-token-hashes | moduta/demo/internal-token-hashes | 주소 목록 | 읽기 전용 디렉터리 | 재독 검증, 재시작 없음 |
| daejeon/report | report-flyway | moduta/demo/flyway/report.region-002 | SPRING_FLYWAY_PASSWORD | 전용 Job 환경변수 | 다음 승인 Job만 |
| daejeon/prediction | prediction-secrets | moduta/demo/prediction.region-002 | MODUTA_INTERNAL_TOKEN, SPRING_DATASOURCE_PASSWORD | 개별 환경변수 | 승인 후 순차 교체 |
| daejeon/prediction | prediction-token-hashes | moduta/demo/internal-token-hashes | 주소 목록 | 읽기 전용 디렉터리 | 재독 검증, 재시작 없음 |
| daejeon/prediction | prediction-flyway | moduta/demo/flyway/prediction.region-002 | SPRING_FLYWAY_PASSWORD | 전용 Job 환경변수 | 다음 승인 Job만 |
| central/kafka-replay | kafka-replay | moduta/demo/kafka-replay/central | Kafka 키 미정 | 전용 Job 보류 | 재실행 금지 |
| region-001/kafka-replay | kafka-replay | moduta/demo/kafka-replay/region-001 | Kafka 키 미정 | 전용 Job 보류 | 재실행 금지 |
| region-002/kafka-replay | kafka-replay | moduta/demo/kafka-replay/region-002 | Kafka 키 미정 | 전용 Job 보류 | 재실행 금지 |

재전송 전용 인증 SA는 `vso-kafka-replay`, 실행 SA는 `kafka-replay`다. Outbox는 원래 업무 SA와 업무 Secret의 DB 암호만 재사용한다. notification 외부 경로, 관리자 웹, AI의 보류 사유는 [호환성 표](vault-compatibility.md)에 있다.
