# Vault 공급 계약과 애플리케이션 대조

배포 단위별 경로·인증 주체·Secret·키는 [공급표](vault-matrix.md), 준비와 복구는 [운영 절차](vault.md), 교체와 폐기는 [비밀값 교체 절차](vault-rotation.md)를 따른다. 여기서는 **애플리케이션이 실제로 읽는 설정과 남은 결정**을 구분한다. 아래 경로는 KV v2 마운트 `moduta`를 포함한 논리 경로다. 후보 구성은 기존 GitOps 배포 입력과 분리한다.

## 대조 기준

| 대상 | 확인한 버전과 근거 |
| --- | --- |
| 인프라 | [develop 049990d의 배포 단위와 Pod 생성 규칙](https://github.com/MoDuTa/infra/blob/049990d6ba40ac1eb40080d62d4026353f714827/scripts/gitops/catalog.py), [운영·복구 검사](../scripts/gitops/release.py) |
| 백엔드 | [develop 266cdc6의 디렉터리 설계 7.5](https://github.com/MoDuTa/backend/blob/266cdc696ccb37869f3153fd9049c07b56b33791/docs/백엔드_디렉터리_설계.md#L891-L1000), [7.7](https://github.com/MoDuTa/backend/blob/266cdc696ccb37869f3153fd9049c07b56b33791/docs/백엔드_디렉터리_설계.md#L1070-L1126), [비밀값 목록 #89](https://github.com/MoDuTa/backend/issues/89), [관리자 웹 Redis #212](https://github.com/MoDuTa/backend/issues/212) |
| 관리자 웹 | [develop 56c1efa](https://github.com/MoDuTa/admin-web/tree/56c1efa490ed2a97f20b2f4695d06a02a5d4e3d3), 별도 [PR #13](https://github.com/MoDuTa/admin-web/pull/13)의 [서버 세션 코드 9a58969](https://github.com/MoDuTa/admin-web/blob/9a58969f135aad03684445a8dde457d2baf50db2/src/lib/admin/session-store.ts) |
| AI | [develop 3d561b5의 예측 API](https://github.com/MoDuTa/ai-backend/blob/3d561b5c35d3c9055e2c568c5d42ffd2c16d6e21/src/ai_backend/api/main.py), 백엔드 [예측 명세 PR #238](https://github.com/MoDuTa/backend/pull/238) |

백엔드 [후속 변경 4건](https://github.com/MoDuTa/backend/compare/266cdc696ccb37869f3153fd9049c07b56b33791...d0f9a544223394026563b606dd738b583fd76733)까지 확인했다. report·policy 구현과 integration·account 문서 변경에서 위 공급 규격과 인증 설정은 바뀌지 않았다.

대조 당시 백엔드 #89와 #212는 모두 열려 있었다. **합의 완료**는 공급 규격, **구현 완료**는 해당 버전에서 확인한 코드에 한정한다. **추가 백엔드 협의 필요**인 이름·형식·권한은 공급표의 운영 허용 목록에 임의로 추가하지 않는다. 합의된 값도 **실제 운영 전 생성 필요** 상태다. 발급·등록, 실제 AWS·EKS·Vault 연결과 애플리케이션 기동 시험은 **이번 개발 범위 제외**다. 로컬에서 후보를 렌더링하거나 모의 입력을 검증해도 실제 운영 승인을 대신할 수 없다.

## 기존 GitOps와 후보의 연결

중앙 백엔드 12개와 서울·대전 각 7개가 합쳐서 26개다. 관리자 웹까지 Deployment 27개, DB를 쓰는 중앙 11개와 지역 14개에 Flyway Job 25개가 대응한다. `{s}`는 Service 이름, `{주소}`는 `{s}.{네임스페이스}`다. 두 지역의 이미지 키가 `rental-regional`로 같아도 `rental.region-001`과 `rental.region-002`는 서로 다른 주체다. 중앙도 `rental.central`로 구분한다.

| 용도 | 기존 GitOps 참조 | 백엔드 합의와 후보의 차이 |
| --- | --- | --- |
| 업무 | SA `{s}-app`, Secret `{s}-runtime`과 DB용 `{s}-app` | 합의상 SA `{s}`의 역할을 기존 Pod SA와 VSO 인증 전용 `vso-{s}-app`으로 나눈다. 업무 비밀값은 `{s}-secrets` 한 곳에서만 공급한다. 설계의 `envFrom`을 개별 `secretKeyRef`로 좁혀 승인된 환경 변수명은 유지한다. |
| 외부 발급 | 별도 참조 없음 | 업무와 같은 VSO 인증 주체를 쓰되 `{s}-external`을 분리한다. 승인한 이름만 허용한다. |
| 호출자 검증 | `{s}-hashes` 볼륨 | `{s}-token-hashes`로 연결한다. 환경 변수에 해시를 넣지 않는다. |
| Flyway | SA와 Secret 모두 `{s}-flyway`, Secret에서 URL과 비밀번호 참조 | Job SA와 Secret 이름을 유지하고 `vso-{s}-flyway`로 동기화한다. Secret에는 비밀번호만 둔다. |
| 실패 토픽 재전송 | 상시 실행 Job 없음 | 네임스페이스별 전용 SA·Secret `kafka-replay`와 VSO 인증 전용 `vso-kafka-replay`를 분리한다. |

[참조 전환 후보](../scripts/gitops/vault_consumers.py)와 [공급 정의](../scripts/gitops/vault_contract.py)를 함께 검토한다. 구·신 Secret을 동시에 환경 변수로 읽거나 두 공급자가 한 대상에 쓰게 하지 않는다. 백엔드 설계는 업무·외부 인증정보 변경 시 VSO 재시작을 제안한다. 기존 배포 잠금과 승인, DB 연결 수·노드 용량 검사를 지키기 위해 후보는 `rolloutRestartTargets`를 비우고 승인된 순차 교체로 환경 변수를 갱신한다.

VSO에 쓰는 SA를 업무 Pod에 할당하지 않는다. Vault 권한만으로 동일 네임스페이스의 다른 Pod가 Secret을 참조하는 것을 막을 수 없다. Pod·Job 작성 권한, SA 사용 권한, Secret 참조와 VSO 자원 변경 권한을 함께 점검한다.

## DB와 Flyway

[공통 설정 코드](https://github.com/MoDuTa/backend/blob/266cdc696ccb37869f3153fd9049c07b56b33791/common/persistence/src/main/java/com/moduta/common/persistence/PersistenceEnvironmentPostProcessor.java)가 주소에서 정한 스키마로 `spring.datasource.username`과 `spring.flyway.user`의 기본값을 만든다. 기존 GitOps는 `SPRING_DATASOURCE_USERNAME`과 `SPRING_FLYWAY_USER`를 직접 넣지 않는다. 이 이름을 Vault에 등록하지 않는다. 지역에서는 `MODUTA_TENANT_ID`를 앞자리 0이 있는 문자열로 전달한다.

| 소비자 | 연결과 계정 | Vault에 두는 값 |
| --- | --- | --- |
| 업무 Pod | `SPRING_DATASOURCE_URL`, `{스키마}_app`, `SPRING_FLYWAY_ENABLED=false` | `moduta/demo/{주소}`의 `SPRING_DATASOURCE_PASSWORD` |
| [MigrationApplication](https://github.com/MoDuTa/backend/blob/266cdc696ccb37869f3153fd9049c07b56b33791/common/persistence/src/main/java/com/moduta/common/persistence/MigrationApplication.java) | `SPRING_FLYWAY_URL`로 RDS에 직접 연결, `{스키마}_flyway` | `moduta/demo/flyway/{주소}`의 `SPRING_FLYWAY_PASSWORD` 하나 |

두 URL은 `{s}-db-public` ConfigMap의 각 키로 분리한다. 주소나 쿼리에 계정·암호를 넣지 않는다. `sslmode=verify-full`과 `moduta-ca` ConfigMap에서 읽기 전용으로 마운트한 `/etc/moduta/ca/rds.pem`의 공개 CA를 확인한다. 각각 자기 스키마만 사용해야 한다. 예컨대 서울의 `r001_rental_app`과 `r001_rental_flyway`에는 대전의 `r002_rental` 권한이 없어야 한다. Gateway와 관리자 웹에는 두 자격 모두 없다.

**동일 이름의 Flyway Secret이 이미 있으면 전환을 멈춘다.** 후보의 `create=true`, `overwrite=false`는 [기존 Secret 소유권](https://github.com/hashicorp/vault-secrets-operator/blob/v1.6.2/helpers/secrets.go#L210-L234)을 검사한다. 이전 공급자가 있다면 동기화와 신규 Job을 중지하고 진행 중인 Job의 종료, 기존 입력의 복구 가능성, 공개 URL과 전용 Vault 경로 준비를 먼저 확인한다. 운영 승인 아래 이전 공급자의 쓰기를 해제하고 대상 이름을 비운 뒤 VSO의 소유권과 비밀번호 단일 키, 신규 참조를 검증한다. 덮어쓰기를 강제하지 않는다. 전환에 실패하면 이전 공급 방식과 해당 참조를 함께 복구할 때까지 Job을 보류한다.

백엔드 [PR #171](https://github.com/MoDuTa/backend/pull/171)은 `0bbf8b3`으로 병합됐다. 대조한 [백엔드 CI](https://github.com/MoDuTa/backend/blob/266cdc696ccb37869f3153fd9049c07b56b33791/.github/workflows/backend-ci.yml#L143-L159)에는 이전 정상 버전과 신규 스키마의 호환성 시험 및 결과 보관 단계가 있다.

1. [증빙 인계 기준](https://github.com/MoDuTa/backend/blob/266cdc696ccb37869f3153fd9049c07b56b33791/ci/README.md#L75-L159)에 따라 보호된 원본 `main` Push의 성공한 비교 행만 사전 증빙 후보로 받는다. PR·로컬 결과와 `NO_PREVIOUS_DEPLOYMENT`, `NO_NEW_SQL`은 호환성 통과 증빙에서 제외한다.
2. [전체 동기화](../argocd/README.md#flyway와-용량)에서 같은 digest의 PreSync Job이 성공해야 업무 Pod를 교체한다. 실패·시간 초과 시 배포를 멈춘다. Flyway Secret 교체로 Job을 시작하거나 업무 Secret을 Job에 일괄 주입하지 않는다.
3. 실제 DB 적용 이력과 복구 대상 이미지·버전을 따로 대조한다. `compatibleWith`가 승인된 복구 대상과 일치하고 `checkedSchema`와 `currentSchema`가 같아야 한다. 이력이 불명확하면 중단한다. [기존 복구 승인](../argocd/README.md#판정과-복구)과 이전 Job 제외 절차를 유지한다.

## Kafka와 Redis

### Kafka

Gateway를 제외한 [서비스 18개 모듈](https://github.com/MoDuTa/backend/tree/266cdc696ccb37869f3153fd9049c07b56b33791/services)의 Gradle 설정에서 `common.event`를 확인했다. [공통 설계 4.12](https://github.com/MoDuTa/backend/blob/266cdc696ccb37869f3153fd9049c07b56b33791/docs/백엔드_디렉터리_설계.md#L612-L617)의 계정 단위는 배포 주소다. `SASL_SSL`, SCRAM-SHA-512, 공개 CA `/etc/moduta/ca/kafka.pem`을 사용한다. `SPRING_KAFKA_BOOTSTRAP_SERVERS`는 주소다. `SPRING_KAFKA_*` 중 비밀번호를 담는 정확한 설정 키·형식은 #89에서 확인해야 한다. 모듈 의존성만으로 발행·구독 권한을 열지 않는다.

| 실행 주체 | 허용 범위 |
| --- | --- |
| 업무 Pod | 자기 업무 경로의 자격으로 승인된 토픽과 소비 그룹만 사용한다. Gateway와 웹·AI는 제외한다. |
| [DeadLetterReplayApplication](https://github.com/MoDuTa/backend/blob/266cdc696ccb37869f3153fd9049c07b56b33791/common/event/src/main/java/com/moduta/common/event/replay/DeadLetterReplayApplication.java) | `moduta/demo/kafka-replay/{네임스페이스}`의 전용 계정 `kafka-replay.{네임스페이스}`만 사용한다. 지정된 실패 토픽 읽기, 원래 토픽 쓰기, `{그룹}-dlt-replay` 읽기만 허용한다. DB에 접근하지 않는다. |
| [OutboxResendApplication](https://github.com/MoDuTa/backend/blob/266cdc696ccb37869f3153fd9049c07b56b33791/common/event/src/main/java/com/moduta/common/event/outbox/OutboxResendApplication.java) | 업무 SA와 Secret의 실행 계정으로 DB의 재발송 대상만 변경한다. 실제 발송은 업무 서비스가 담당한다. 재전송 전용 자격과 Flyway 자격을 주지 않는다. |

재전송 경로와 인증 역할이 후보에 있어도 키 승인 전에는 재전송 Secret과 Job을 활성화하지 않는다. 12월 28일 합의에 따라 [Kafka ACL](../terraform/modules/kafka/README.md#토픽과-컨슈머-그룹별-acl)은 기존 백엔드 서비스의 소비 그룹 접두사 정책을 유지한다. [인프라 배포 계정](tenant-topics.md)은 일반 그룹과 실제 쓰는 재시도 그룹을 이름별로만 등록한다. 재처리 그룹은 전용 계정으로 분리하며 승인 전에는 기본 거부를 유지한다. 지역에서 중앙 원본에 다시 쓸 때도 승인한 이름만 허용한다. 지자체별 분리가 끝나기 전에는 지역 계정과 재전송 계정에 `central.account.withdrawal-confirmed-region`과 `central.account.first-login-completed-region` 읽기 권한을 주지 않는다.

### Redis

[기존 ACL](../terraform/modules/redis/README.md#용도별-접근-권한)과 백엔드 합의를 기준으로, TLS 인증서·호스트 이름과 각 배포의 전용 사용자를 확인한다. `SPRING_DATA_REDIS_PASSWORD`는 자기 업무 경로에서만 받는다. 주소·포트·사용자명은 공개 연결 설정이다. 무인증·공용 사용자, 전체 키 조회와 관리 명령을 허용하지 않는다.

| 배포 | 허용할 키 범위와 확인 사항 |
| --- | --- |
| 중앙 account | `account:session:*` 읽기·쓰기 |
| 중앙 gateway | `gateway:limit:*` 읽기·쓰기, `account:session:*` 읽기 전용 |
| 중앙 tenant / policy | `tenant:status:*`는 tenant가 갱신하고 policy는 읽기만 한다. |
| 지역 station / integration | `tenant:status:001` 또는 `tenant:status:002` 중 자기 번호만 읽는다. [integration의 빌드 설정](https://github.com/MoDuTa/backend/blob/266cdc696ccb37869f3153fd9049c07b56b33791/services/integration/build.gradle.kts)에서 Redis 직접 의존은 확인되지 않았다. 실제 소비 경로와 명령 확인이 필요하다. |

## 내부 토큰과 해시 파일

인프라팀이 업무 주소별로 독립된 `MODUTA_INTERNAL_TOKEN`을 준비한다. 검증자는 `moduta/demo/internal-token-hashes`에서 받은 Secret을 `/etc/moduta/hashes`에 읽기 전용 디렉터리로 마운트한다. `subPath`를 쓰지 않는다. `MODUTA_INTERNAL_TOKEN_HASHES_DIR`로 경로를 알리고 로컬·시험용 고정 목록과 함께 설정하지 않는다.

- [InternalTokenVerifier](https://github.com/MoDuTa/backend/blob/266cdc696ccb37869f3153fd9049c07b56b33791/common/web/src/main/java/com/moduta/common/web/auth/InternalTokenVerifier.java)는 주소와 같은 파일명으로 찾는다. UTF-8 토큰의 SHA-256을 소문자 16진수 64자로 넣는다. 교체 중에는 같은 파일에 구·신 해시를 줄바꿈 또는 쉼표로 구분한다. [기본 재독 주기](https://github.com/MoDuTa/backend/blob/266cdc696ccb37869f3153fd9049c07b56b33791/common/web/src/main/java/com/moduta/common/web/auth/InternalAuthProperties.java)는 1분이다.
- 한 주소의 구·신 해시를 다른 주소에서 재사용하지 않는다. 예를 들어 두 지역의 rental이 해시를 공유하면 같은 토큰으로 다른 지역 요청까지 인증될 수 있다.
- 최초 유효 목록이 비면 기동에 실패한다. 갱신 중 잘못된 파일은 그 주소의 직전 값을 유지하며 폴더 전체가 비면 이전 목록을 유지한다. 마지막 파일 삭제나 빈 파일로 폐기를 판정하지 않는다. 마지막 호출자는 어떤 사용 중인 토큰과도 맞지 않는 폐기용 해시로 교체하고 거부를 확인한다.
- VSO 동기화, Secret 볼륨 반영, 수신 프로세스의 재독은 서로 다른 단계다. 해시만 바뀌면 재시작하지 않는다. 모든 수신 Pod의 신·구 해시 수용을 확인한 뒤 발신 Pod만 순차 교체하고 구 토큰 사용 종료를 확인한 뒤 구 해시를 폐기한다. 재독과 실제 거부가 확인되지 않으면 다음 단계로 넘어가지 않는다.
- [Gateway 발신 코드](https://github.com/MoDuTa/backend/blob/266cdc696ccb37869f3153fd9049c07b56b33791/gateway/src/main/java/com/moduta/gateway/route/GatewayForwarder.java)는 자기 토큰을 사용한다. [Gateway 의존성](https://github.com/MoDuTa/backend/blob/266cdc696ccb37869f3153fd9049c07b56b33791/gateway/build.gradle.kts)에는 `common.web`이 없다. 기존 해시 볼륨 참조만으로 Gateway가 같은 방식으로 재독한다고 판정하지 않는다.

## 외부 발급 인증정보

[백엔드 #89의 외부 인증 합의](https://github.com/MoDuTa/backend/issues/89#issuecomment-8015592466)에 따라 인프라팀이 경로를 준비한다. 발급받은 서비스 담당자는 자기 외부 경로에만 `patch` 권한을 갖고 `vault kv patch -method=patch`로 갱신한다. 전체 교체인 `put`이나 업무·Flyway 경로의 변경 권한을 부여하지 않는다. 발급·입력·회전 과정에서 원문을 명령 이력, 화면, PR, 로그로 전달하지 않는다.

| 경로와 Secret | 허용 범위 및 확인 사항 |
| --- | --- |
| `moduta/demo/external/account.central` → `account-external` | [OctomoClient](https://github.com/MoDuTa/backend/blob/266cdc696ccb37869f3153fd9049c07b56b33791/services/account/src/main/java/com/moduta/account/infra/client/OctomoClient.java)의 `moduta.account.octomo.api-key`에 대응하는 `^MODUTA_ACCOUNT_OCTOMO_API_KEY$`만 승인됐다. 로컬 `OCTOMO_API_KEY`는 제외한다. 기동에 성공해도 누락 시 가입이 막히므로 승인 후 문자 확인까지 시험한다. 카카오·네이버 로그인은 협의 중이다. |
| `moduta/demo/external/notification.central` → `notification-external` | 푸시·운영 채널의 발급 주체와 키 이름·형식 미확정이다. 목록 확정 전에는 공급 리소스와 소비 참조를 만들지 않는다. |

KV v2 ACL은 한 경로 안에서 담당자별 키를 격리하지 못한다. 같은 서비스의 발급자 간 격리가 필요하면 경로를 먼저 나눈다. 허용 목록에 없는 DB·토큰·JVM 설정이 외부 경로에 들어가더라도 Secret에 남지 않아야 한다. 전체 이름에 일치하는 필터는 필수 키의 누락과 빈 값까지 검사하지 않는다. 별도 승인된 담당자가 실제 동기화 결과의 키와 필수 값 존재 여부를 확인하고 결과만 기록한다. 교체 시 새 인증정보의 사용을 모든 대상 Pod에서 확인한 뒤 발급처에서 기존 자격을 회수한다.

## 관리자 웹과 AI의 활성화 조건

### 관리자 웹

[백엔드 #212](https://github.com/MoDuTa/backend/issues/212)는 공통 Redis 사용을 조건부로 허용했다. 전용 업무 경로 `moduta/demo/admin-web.central`, 전용 사용자와 `admin-web:*` 범위가 합의됐다. 서버 전용 Secret을 분리하고 DB·Kafka와 백엔드 내부 토큰을 공급하지 않는다. 대조 시점에 [관리자 웹 PR #13](https://github.com/MoDuTa/admin-web/pull/13)은 열려 있고, `develop`의 운영 소비 규격과 #212 공통 문서 반영은 확인되지 않았다. 다음은 [PR 후보](https://github.com/MoDuTa/admin-web/blob/9a58969f135aad03684445a8dde457d2baf50db2/README.md#L25-L35)이며 최종 승인까지 공급을 보류한다.

| 구분 | PR 구현과 운영 전 확인 사항 |
| --- | --- |
| 비밀값 | `ADMIN_SESSION_REDIS_PASSWORD`, `ADMIN_SESSION_ENCRYPTION_KEY`. 후자는 AES-256-GCM용 독립적인 32바이트 난수의 표준 Base64 44자이며 패딩을 포함하고 개행을 제외한다. 두 Pod에 같은 버전을 적용한다. |
| 서버 연결 | `ADMIN_SESSION_REDIS_HOST`, `ADMIN_SESSION_REDIS_PORT`, `ADMIN_SESSION_REDIS_USERNAME`을 별도 설정한다. 로컬 전용 `ADMIN_SESSION_REDIS_URL`은 제외한다. TLS 1.2 이상, Node 기반 이미지의 공인 CA와 호스트 검증을 실제 환경에서 확인한다. |
| 권한과 만료 | `GET`, `SET`, `DEL`, `EVAL` 제안과 실제 스크립트를 대조한다. 모든 키에 TTL을 적용한다. 세션 절대 만료를 넘기지 않고 갱신 잠금은 최대 30초다. 갱신 응답 유실·잠금 만료 시 같은 토큰을 다시 보내지 않는다. |
| 회전과 장애 | 현재 후보는 이전 암호화 키로 복호화하는 경로가 없다. 키 변경 전 재로그인을 안내하고 두 버전이 섞여 요청을 처리하지 않도록 전환한다. Redis 장애 시 접근을 차단하고 세션 소실 시 재로그인한다. |

[관리자 웹 전송 보호와 로그아웃 점검](https://github.com/MoDuTa/admin-web/blob/9a58969f135aad03684445a8dde457d2baf50db2/README.md)도 필요하다. 로그인 허용 전 웹 서버와 Gateway 사이의 상호 인증과 전송 암호화를 별도로 검증한다. Redis TLS만으로 이 구간을 보호할 수 없다. 세션 교체 중 로그아웃에서 이전 식별자를 최대 60초 동안 종료 용도로만 사용하는지, 삭제 응답 유실 후 복구와 Account 종료까지 확인되는지 시험한다.

브라우저에는 임의 세션 식별자만 보낸다. 권한은 Account를 통해 확인한다. 비밀값을 `NEXT_PUBLIC_`, 클라이언트 번들·로그, Docker 빌드 인자, 정적 파일이나 Git에 넣지 않는다. 웹 담당자가 서버 키·회전·세션 만료 규격을, 백엔드와 인프라 담당자가 Redis 명령과 전용 사용자 권한을 확정해야 한다.

### AI 추론

지역 prediction에서 `ai-inference.ai.svc.cluster.local:8000`을 호출한다. 대조 당시 미병합인 [백엔드 PR #238의 제안](https://github.com/MoDuTa/backend/blob/44957fc6dbbf8adc99302bea7b53ca9b7d730689/docs/prediction/Prediction_기능명세서.md)과 #89에 따라 서울·대전의 AI 전용 토큰은 각각 다른 값으로 준비한다. 발신자는 자기 업무 경로에서만 읽는다. 일반 `MODUTA_INTERNAL_TOKEN`을 AI로 보내지 않는다.

AI 서버는 AI 전용 주체로 `moduta/demo/ai-token-hashes`의 `prediction.region-001`, `prediction.region-002` 검증값만 받는 안이다. 일반 내부 해시와 양방향으로 섞지 않는다. [현재 예측 API](https://github.com/MoDuTa/ai-backend/blob/3d561b5c35d3c9055e2c568c5d42ffd2c16d6e21/src/ai_backend/api/main.py#L116-L130)는 URL과 본문의 지자체 ID를 대조한다. 해당 코드에서 AI 전용 토큰 검증과 해시 파일 재독은 확인되지 않았다. `MODUTA_AI_TOKEN` 이름, 해시 경로·형식, AI 측 SA·Secret, 회전 중 신·구 토큰 수용과 폐기 확인 방법은 두 팀의 합의 및 소비 구현 전까지 보류한다. AI에 일반 업무 Secret·DB·Kafka·Redis 권한을 주지 않고 기존 모델 S3와 Pod Identity 권한을 유지한다.

## 서비스별 추가 키와 책임

[백엔드 7.5의 목록](https://github.com/MoDuTa/backend/blob/266cdc696ccb37869f3153fd9049c07b56b33791/docs/백엔드_디렉터리_설계.md#L926-L955)과 [#89의 추가 검토 항목](https://github.com/MoDuTa/backend/issues/89#issuecomment-8007024235)을 적용한다. 아래 경로는 모두 `moduta/demo/` 뒤에 붙는다. **생성·등록은 인프라팀**, 형식·버전·회전 절차 승인과 과거 데이터 호환 확인은 해당 백엔드 담당자가 맡는다. DB·Kafka·Redis 비밀번호, 내부 토큰·해시와 향후 AI 토큰·해시도 이 원칙을 따른다. 외부 발급 인증정보만 위의 담당자별 인계 절차를 따른다.

| 경로와 용도 | 확인한 구현·합의 상태 | 회전 기준과 남은 결정 |
| --- | --- | --- |
| `simulator.central` 단말 개인키 암호화 | [합의 완료](https://github.com/MoDuTa/backend/issues/89#issuecomment-8007568906), [AES-GCM 구현 완료](https://github.com/MoDuTa/backend/blob/266cdc696ccb37869f3153fd9049c07b56b33791/services/simulator/src/main/java/com/moduta/simulator/domain/device/DeviceSecretCipher.java). `MODUTA_SIMULATOR_ENCRYPTION_KEYS_V1`은 무작위 32바이트를 개행 없이 Base64 44자로 인코딩한다. 키 ID는 소문자 영숫자 1~20자다. | V1을 덮어쓰지 않는다. V2 허용 목록 승인·추가와 전체 Pod 반영 확인 후 공개 설정 `MODUTA_SIMULATOR_ENCRYPTION_CURRENTKEYID`를 전환한다. 구 키로 암호화한 데이터가 남아 있으면 유지한다. |
| `rental.region-001`, `rental.region-002` 서버 서명 개인키 | 지자체별 생성에 합의했다. [단말 서명 검사](https://github.com/MoDuTa/backend/blob/266cdc696ccb37869f3153fd9049c07b56b33791/services/rental-regional/src/main/java/com/moduta/rental/regional/application/device/DeviceMessageVerifier.java)만으로 서버 개인키 소비를 확인할 수 없다. | 키 ID·형식·교체 절차를 확정한다. 서명·봉인 공개키와 ID만 담당자에게 넘기고 ROOT가 대여 시험 전 API-SIM-02로 등록한다. |
| 같은 지역 rental의 봉인 개인키 | 지역별 분리와 교체 중 구·신 키 병행이 합의됐다. | 운영 키 이름·형식과 기존 봉인 자료의 복호화 종료 시점 협의가 필요하다. |
| 같은 지역 rental의 세션 키 암호화 | 지역별 분리가 필요하다. | 키 이름·형식과 세션 수명 및 과거 데이터 처리 기준을 확정한 뒤 교체한다. |
| `billing.central`과 `account.central` 이용자 확인값 서명 | 같은 값을 두 업무 경로에 각각 넣기로 합의했다. 상호 Vault 읽기 권한은 주지 않는다. | 계정 서비스가 구·신 값을 먼저 수용하고 Billing 전환 후 구 확인값 만료를 기다리는 안이다. 5분 대기와 이중 검증 지원은 승인 전이다. |
| `account.central` JWT 서명 | [설정](https://github.com/MoDuTa/backend/blob/266cdc696ccb37869f3153fd9049c07b56b33791/services/account/src/main/java/com/moduta/account/config/SigningProperties.java)과 [서명 구현](https://github.com/MoDuTa/backend/blob/266cdc696ccb37869f3153fd9049c07b56b33791/services/account/src/main/java/com/moduta/account/application/session/SigningKeys.java)은 `moduta.account.signing.privateKey` 한 개, RSA PKCS#8, RS256, 2048비트 이상 및 현재 공개키 일치를 검사한다. | 공개키 목록의 CURRENT·NEXT·PREVIOUS와 유효기간을 확인한다. 복수 개인키 동시 주입은 확인되지 않았다. 환경 변수명과 교체 순서를 합의한다. |
| `account.central` 개인정보 암호화 | [PersonalData](https://github.com/MoDuTa/backend/blob/266cdc696ccb37869f3153fd9049c07b56b33791/services/account/src/main/java/com/moduta/account/domain/PersonalData.java)의 `cipher`는 AES-GCM이며 저장한 헤더의 키 버전으로 복호화한다. | 기존 개인정보 복호화·이관 확인 전 구 버전을 버리지 않는다. |
| 같은 account의 전화번호 검색 | [SignupPhones](https://github.com/MoDuTa/backend/blob/266cdc696ccb37869f3153fd9049c07b56b33791/services/account/src/main/java/com/moduta/account/application/signup/SignupPhones.java)는 `phone`으로 HmacSHA256 대조값을 구한다. | DB `phone_key_epoch`와 설정 버전이 다르면 실패한다. 교체 전 문자 요청과 증표의 키도 보존한다. |
| 같은 account의 본인 대조 | `identity`의 보유 버전 목록을 읽는다. | 과거 대조값을 검증할 수 있는 기간과 전환 기준을 합의한다. |
| 같은 account의 복구 코드 검증 | `recovery`가 별도 목적 키로 지정돼 있다. 실제 복구 흐름의 사용 여부를 추가 확인한다. | 기발급 코드의 만료·폐기와 버전 전환을 함께 정한다. |
| `gateway.central` 요청 한도 대조 | [RequestLimits](https://github.com/MoDuTa/backend/blob/266cdc696ccb37869f3153fd9049c07b56b33791/gateway/src/main/java/com/moduta/gateway/limit/RequestLimits.java)가 `moduta.gateway.limit-key`를 UTF-8로 읽어 HmacSHA256에 사용한다. 빈 키면 한도 검사가 실패한다. | 모든 Pod에서 같은 키를 사용한다. 카운터 분리로 한도 우회가 발생하지 않게 전환 시점·키 길이·환경 변수명을 확정한다. |
| `notification.central` 푸시 토큰 암호화 | `token_cipher` 용도만 확인했다. 외부 발급 경로와 분리한다. | 키명·형식과 기존 토큰 재암호화 절차를 협의한다. |
| `policy.central` 승인 근거 증빙 암호화 | `evidence_cipher` 용도만 확인했다. | 키명·형식과 증빙 보존 중 과거 자료 복호화 기준을 협의한다. |
| `statistics.central` 익명 키 솔트 | 전국 공통 고정값으로 합의했다. | 최초 한 번 준비하고 **정기 교체하지 않는다**. 복원 시 기존 값을 보존한다. |

Account 보호 키 4종은 `moduta.account.protection.{용도}.keys.{버전}`에 용도마다 서로 다른 Base64 문자열을 사용한다. 디코딩한 길이는 각각 32바이트이며 `moduta.account.protection.{용도}.version`은 1 이상의 정수다. 숫자 버전이 있는 설정을 실제 환경 변수로 바인딩하고 이전 버전 목록까지 읽는지 확인해야 한다.

설계에만 있는 값과 Spring 속성만 확인한 값은 실제 환경 변수 이름·형식·길이·초기 생성법과 소비 코드를 담당자에게 확인한다. 키가 미확정인 기능의 운영 활성화를 보류하며 예시 값, 빈 값 또는 다른 용도의 키로 대체하지 않는다.
