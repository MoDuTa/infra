# 세션·호출 제한·지자체 상태 참고용 ElastiCache Redis OSS

[환경별 설정](../../README.md#데이터-계층-활성화) · [모의 테스트](tests/redis.tftest.hcl) · [시험일별 종료와 복원](../../../README.md#시험일별-종료와-복원)

## 구현한 구성

demo의 [v0.45 공개 견적](../../../README.md#비용-관리)은 `cache.t4g.micro` 한 대, 72시간 기준 세전 1.73 USD다. Redis OSS 복제 그룹 한 개를 클러스터 모드 비활성으로 만들고 Primary 1대, Replica 0대로 구성한다. Multi-AZ와 자동 장애 전환은 꺼져 있다. 장애 시 세션·호출 제한 데이터가 소실될 수 있다.

| 모듈 입력 | 기준 |
| --- | --- |
| `environment`, `vpc_id`, `data_subnet_ids` | 환경 루트가 이름, VPC 및 두 AZ의 격리 서브넷을 전달한다. |
| `client_security_group_ids` | 서비스 이름과 승인된 SG ID의 맵. 기본 `{}`이며 지정된 SG에서만 TCP 6379를 허용한다. |
| `eks_cluster_security_group_id` | 환경 EKS의 공용 SG ID. 미사용 시 `null`. 서비스 이름과 무관하게 같은 ID를 수신 규칙 생성 전에 거부한다. |
| `engine_version` | `"7.0"` 또는 `"7.1"` 필수. 7.1은 제안값이다. 승인 후 [버전](https://docs.aws.amazon.com/AmazonElastiCache/latest/dg/engine-versions.html)과 클라이언트 호환성을 확인한다. |
| `node_type` | demo는 신청 사양으로 제한한다. sandbox는 로컬 모의 시험에서만 `cache.t3.micro` 또는 `cache.t4g.micro`를 명시한다. [지원 유형](https://docs.aws.amazon.com/AmazonElastiCache/latest/dg/CacheNodes.SupportedTypes.html)과 비용은 demo 구축 승인 후 서울 리전에서 재확인한다. |
| `user_group_id` | 같은 계정·리전에 준비한 Redis OSS 사용자 그룹 한 개. 영문 소문자로 시작하고 소문자·숫자 및 단어 사이의 하이픈으로 최대 40자다. |

환경 출력 `redis`는 `replication_group_id`(예시 `moduta-demo-redis`), `arn`, `primary_endpoint_address`, `port`, `subnet_group_name`, `security_group_id`, `client_security_group_ids`, `transit_encryption_enabled`를 제공한다.

[AWS 생성 API](https://docs.aws.amazon.com/AmazonElastiCache/latest/APIReference/API_CreateReplicationGroup.html)는 자동 장애 전환이 꺼진 상태에서 NumCacheClusters 생략 시 1대, 명시할 때는 2~6대로 설명한다. [Provider 6.25.0](https://github.com/hashicorp/terraform-provider-aws/blob/v6.25.0/internal/service/elasticache/replication_group.go#L616-L656)의 상호 배타적인 인수를 섞지 않고 `num_node_groups = 1`과 `replicas_per_node_group = 0`으로 요청한다. 환경 전용 `redis7` 파라미터 그룹을 연결한다. 실제 Primary 한 대와 복제본 부재는 AWS 승인 후 확인한다.

## TLS와 RBAC 준비

[저장 암호화](https://docs.aws.amazon.com/AmazonElastiCache/latest/dg/at-rest-encryption.html)와 [전송 암호화](https://docs.aws.amazon.com/AmazonElastiCache/latest/dg/in-transit-encryption.html)를 켜고 TLS를 `required`로 설정한다. 추가 KMS 키나 사용자를 생성하지 않는다. 이 모듈은 `user_group_ids`에 승인된 ID만 전달한다. 비밀번호, AUTH 토큰, Secret 값은 Terraform에 전달하지 않는다.

**사용자 그룹 ID만으로 실제 인증 정책의 안전성을 보장할 수 없다.** 인프라·백엔드 담당자가 활성화 전에 다음 사항을 확인한다.

1. [Redis OSS RBAC](https://docs.aws.amazon.com/AmazonElastiCache/latest/dg/Clusters.RBAC.html) 그룹과 사용자를 별도로 준비한다. 사용자 이름이 `default`인 비활성 대체 사용자를 만들어 기본 전권 사용자를 교체한다. 비인증 접근을 허용하거나 모든 키에 전권을 주는 사용자가 남아 있으면 연결하지 않는다.
2. 서비스별 사용자와 허용할 명령·키 패턴을 정한다. 세션 생성·만료·폐기, 활성 조회, 제한 카운터 변경 권한을 분리한다. [권한표](#용도별-접근-권한) 밖의 서비스·지자체 키 접근, 전체 삭제와 관리자 명령은 거부한다. 사용자 인증 방식, 주입·회전 절차와 그룹 상태를 확인한 후 ID를 전달한다.
3. 승인된 SG에서 TLS 인증서와 Primary 호스트 이름을 검증한다. 평문 연결, 무인증 요청, 잘못된 인증, 허용 범위 밖의 키·명령이 거부되고 허용한 작업만 성공하는지 확인한다. 미승인 SG의 접속도 차단되어야 한다.
4. 향후 [IAM 인증](https://docs.aws.amazon.com/AmazonElastiCache/latest/dg/auth-iam.html)을 선택하면 전용 역할의 연결 권한, 사용자 이름과 ID 일치, 15분 임시 토큰 갱신, 12시간 연결 제한 전 재인증과 연결 풀 재시도를 검증한다. 현재 워커 역할에는 권한을 추가하지 않는다.

## 용도별 접근 권한

[PR #12의 Redis 추가 리뷰](https://github.com/MoDuTa/infra/pull/12#discussion_r4986641054)에서 팀원이 공통 API·DB 규격 5장, Gateway API 1.4·3.1과 D-GWY-06을 대조해 확인한 기준이다. 이 모듈은 기존 사용자 그룹을 연결한다. 실제 사용자와 키별 ACL은 별도로 검증한다.

| 데이터 용도 | 실제 키 형식 | 소유 서비스 | 읽기 권한 | 쓰기 권한 | TTL 기준 | ACL 검증 기준 | 장애 시 처리 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 로그인 세션 | `account:session:{계정 번호}` | Account | Gateway가 요청별 유효성 확인 | Account만 갱신 | 원본 만료·폐기와 대조 | Gateway의 생성·변경·삭제 거부 | 키 누락·원본 확인 표시·무응답 시 요청마다 Account에 확인 |
| API 요청 횟수 제한 | `gateway:limit:{한도 이름}:{대상}` | Gateway | Gateway만 | Gateway만 | 한도 집계 구간과 별도로 검증 | Account·Rental 등 다른 서비스의 읽기·증가·삭제 거부 | 요청 종류와 세션 검증 결과에 따라 [장애별 기준](#장애별-연동-시험) 적용 |
| 지자체 상태 참고 | `tenant:status:{지자체 번호}` | Tenant | Station 지도 조회, Policy 공개 조회·종료 통지 대조, Integration 자산 등록 결과 조회 | Tenant만 갱신 | 상태 변경 시 갱신과 만료 후 동작 확인 | 참고 서비스의 쓰기 거부 | 누락·모순·조회 실패 시 Tenant에 한 번 확인하고 실패하면 확인 불가 표시 |

- **한도 집계 구간**은 요청 횟수를 세는 기간이고, **TTL**은 Redis 키가 만료되기까지의 시간이다. 둘을 동일하게 가정하지 않는다. 세 용도 모두 정확한 TTL 수치는 후속 협의·검증 대상이다.
- 로그인 한도는 신뢰할 수 있는 IP와 로그인 식별자를 기준으로 검증한다. Gateway 카운터와 Account의 이메일·목적별 업무 제한을 구분한다. 토큰·연락처 원문을 키와 로그에 남기지 않는다.
- 카운터 증가와 최초 만료 설정의 원자성, 동시 요청과 재시도, 집계 구간 경계의 차단·해제를 시험한다. 지자체를 바꿔 전역 한도를 우회할 수 없어야 한다.
- [F-TNT-13·D-TNT-14](https://github.com/MoDuTa/infra/pull/8#discussion_r4974019358)에 따라 대여 가능 여부는 Rental, 이용권 구매 가능 여부는 Billing이 각자 보유한 DB 사본으로 판단한다. 이 용도로 두 서비스에 Redis 권한을 주지 않는다. 대여소 재고는 Station이 관리한다. 일반 지도·검색 응답 캐시는 제외한다.

## 메모리 포화 대응

[AWS Redis OSS 파라미터](https://docs.aws.amazon.com/AmazonElastiCache/latest/dg/ParameterGroups.Engine.html)의 기본 `volatile-lru`는 TTL이 남은 키도 제거할 수 있다. 전용 그룹에 `maxmemory-policy = noeviction`을 지정해 메모리 압박에 따른 축출을 막는다. 정상 TTL 만료나 단일 노드 장애에 따른 손실은 여전히 가능하다. 메모리가 부족하면 추가 할당이 필요한 쓰기가 실패할 수 있다.

1. 메모리 사용률·여유량, 축출·만료 수, 쓰기 오류와 한도 확인 실패율을 함께 관찰한다. 배정된 그룹과 실제 적용값을 대조한다.
2. OOM 오류를 새 카운터나 성공으로 간주하지 않는다. 카운터 쓰기 실패에도 아래 요청별 장애 기준을 적용하고 재시도 폭주를 억제한다. 무차별 키 삭제, 임의 TTL 단축이나 축출 허용으로 복구하지 않는다.
3. 키별 증가 추세, 만료 누락, 비정상 요청을 확인한다. 유입량을 낮추고 원인을 해소한다. 증설은 별도 비용 승인을 받는다. 여유 메모리와 쓰기·만료의 회복, 기존 세션 검증과 제한 초과 차단을 확인한 뒤 트래픽을 복구한다.

## 장애별 연동 시험

**세션이 필요한 요청은 유효성부터 확인한다.** Redis 키의 만료만으로 원본 세션 만료를 판단하지 않는다. 키가 없거나 ‘원본 확인’ 표시가 있거나 Redis가 응답하지 않으면 Gateway는 요청마다 Account 원본에서 세션 ID·버전·활성을 확인한다(F-ACC-20). 최신 상태 재기록은 Account가 담당하며 이전 버전으로 덮어쓰지 않는다.

**Rental 전달 예외는 세션 검증 성공, 대여 사전 조회, 요청 한도 카운터만 장애인 경우에 한한다.** 실제 대여 승인, 미검증 세션, 정상적으로 계산한 한도 초과에는 적용하지 않는다.

Terraform 모의 검사는 파라미터 그룹 연결, TLS·저장 암호화, RBAC 그룹 ID와 노드 구성을 확인한다. 아래 표는 실제 연동 시험의 기대 결과다. ‘—’는 리뷰에서 특정 코드를 정하지 않았거나 단일 응답 코드가 적용되지 않는 경우다.

| 장애 발생 상황 | 사전 조건 | 기대 동작 | HTTP 응답 코드 | 애플리케이션 오류 코드 | 검증 방법 | 검증 상태 |
| --- | --- | --- | --- | --- | --- | --- |
| 세션 키 누락·원본 확인 표시·Redis 무응답 | 유효한 토큰, Account 응답 가능 | 요청마다 Account 원본 확인 후 유효한 세션만 다음 검사로 진행 | — | — | 세 조건을 각각 재현해 연속 요청 수와 원본 확인 횟수를 대조 | 연동 대기 |
| 세션 만료·로그아웃·교체 | 원본에서 무효 확인 | 이전 세션 거부 | — | — | Redis에 이전 값이 남아도 보호 API에 전달되지 않는지 확인 | 연동 대기 |
| Account 원본 확인 불가 | 원본 확인이 필요하고 1초 이내 응답 없음 | 요청 차단 | 503 | `GWY_SESSION_CHECK_UNAVAILABLE` | 응답을 지연시켜 오류와 하위 서비스 미호출 확인 | 연동 대기 |
| 요청 한도 초과 | 카운터 정상, 집계 구간 한도 초과 | 요청 거부 및 `Retry-After` 반환 | 429 | — | 한도 직전·초과·구간 종료 요청과 응답 헤더 대조 | 연동 대기 |
| 로그인 카운터 장애 | 한도 확인·증가 실패 | 로그인 차단 | 503 | `GWY_LIMIT_UNAVAILABLE` | 로그인 처리·세션 발급이 없는지 확인 | 연동 대기 |
| 인증번호 발송 카운터 장애 | 한도 확인·증가 실패 | 인증번호 발송 차단 | 503 | `GWY_LIMIT_UNAVAILABLE` | 발급·발송이 없는지 확인 | 연동 대기 |
| 비밀번호 재설정 카운터 장애 | 한도 확인·증가 실패 | 비밀번호 재설정 차단 | 503 | `GWY_LIMIT_UNAVAILABLE` | 재설정 처리·변경이 없는지 확인 | 연동 대기 |
| 가입 동의 제시 목록 생성 카운터 장애 | 한도 확인·증가 실패 | 목록 생성 차단 | — | — | 생성 처리 미호출 확인 | 연동 대기 |
| 대여 사전 조회 카운터 장애 | 세션 검증 성공, 카운터만 실패 | Rental에 사전 조회 전달 | — | — | Rental 조회 호출과 실제 대여 승인 미실행 확인 | 연동 대기 |
| 대여 예외 범위 이탈 | 세션 확인 실패 또는 실제 대여 승인 요청 | 사전 조회 예외 적용 금지 | — | — | 두 조건을 따로 시험해 세션 검증·승인 절차 우회가 없는지 확인 | 연동 대기 |
| 지자체 상태 누락·모순·조회 실패 | 상태 참고 업무에서 발생 | Tenant에 한 번 확인하고 실패하면 상태를 확인할 수 없다고 표시 | — | — | 네 업무에서 원본 호출 횟수와 성공·실패 표시 확인 | 연동 대기 |
| 메모리 부족으로 카운터 쓰기 실패 | `noeviction` 적용, 증가 시 OOM | 위 요청별 카운터 장애 기준 적용 | 요청별 | 요청별 | 인증 3종의 503, 가입 동의 차단, 검증된 사전 조회 전달과 미만료 키 보존 확인 | 연동 대기 |
| Redis 전체 장애 | 연결 중단 | 세션·한도·지자체 상태를 각각 해당 기준으로 처리 | 요청별 | 요청별 | 원본 확인 성공만으로 인증 요청 한도를 건너뛰지 않는지, 대여·구매 사본 판정이 유지되는지 확인 | 연동 대기 |
| Redis 초기화 후 재개 | 시험 세션 종료 후 재생성 | 상태 복구와 한도 검증 전 인증 요청 재개 보류 | — | — | 종료 세션 거부·재로그인, Tenant 상태 재구성, 카운터 증가·초과 차단·만료 확인 | 연동 대기 |

## 시험 종료와 재개

RDS의 임시 정지와 달리 노드 기반 Redis는 유지하거나 [삭제 후 재생성](https://docs.aws.amazon.com/AmazonElastiCache/latest/dg/Clusters.Delete.html)한다. 이 모듈은 자동 백업이나 최종 스냅샷을 설정하지 않는다.

**보존 시험**에서는 기존 입력을 유지하고 세션과 제한 구간의 경과 시간을 기록한다. TTL은 계속 진행된다. 시험 사이에 계속 가동하면 72시간 견적에 노드 489시간이 추가된다. 183시간·159시간의 장기 공백에는 세션과 카운터의 만료 여부를 재개 전에 확인한다. 연속성 시험 범위, 장애 대책과 비용을 먼저 승인받는다.

### 초기화 시험

한 역할이라도 `redis` 접근을 요청한 상태에서 `redis = null`로 바꾸면 [노드 접근 정책](../node-access/main.tf)이 비활성 서비스에 대한 접근 요청을 거부한다.

1. **요청과 세션을 정리한다.** 초기화 승인을 받은 뒤 새 요청을 막고 Account 원본에서 시험 세션을 먼저 종료한다. 발생한 이벤트를 대조한 뒤 클라이언트 서비스와 연결을 내린다. 보존해야 할 세션·카운터가 남으면 삭제를 멈춘다.
2. **Redis 접근만 먼저 회수한다.** Redis 구성을 활성 상태로 유지하고 `node_data_access`의 모든 역할에서 `redis`만 뺀다. `central = ["redis", "kafka"]`는 `central = ["kafka"]`로 바꾼다. 마지막 목적지였다면 `central = []`로 역할 키와 노드 SG를 유지한다. [회수 변경](../node-access/README.md#승인-후-추가회수와-복구)만 별도로 계획하고 검사·검토·승인 후 적용한다.
3. **회수 결과를 확인한다.** Redis SG에서 해당 노드의 TCP 6379 수신 규칙이 사라지고 승인된 수동 SG 규칙과 다른 목적지 접근이 유지되는지 대조한다. 기존 연결 풀을 정리하고 회수한 노드에서 신규 연결이 차단되는지 확인한다. 불일치하면 삭제를 보류한다.
4. **Redis만 삭제한다.** 회수를 확인한 뒤에만 `redis = null`로 바꾼 별도 삭제 계획을 검토한다. 역할 키 삭제나 다른 서비스 변경 없이 복제 그룹과 Redis 전용 자원만 제거되는지 확인한다. [노드 SG 검사](../node-access/README.md#적용-전-노드-sg-참조-검사)를 통과한 저장 계획을 승인 후 적용한다. 기존 사용자 그룹은 외부에서 관리한다. 같은 환경의 Terraform 상태를 통해 삭제 결과를 반영하고 콘솔에서 별도로 삭제하거나 상태를 임의로 지우지 않는다.
5. **재생성과 접근 복원을 검증한다.** 다음 시험 전에 실제 자원과 상태가 다르면 원인을 먼저 대조한다. 필요한 수동 SG와 노드 역할의 승인 목록을 다시 확정한다. 동일한 환경·상태에서 승인된 입력으로 Redis를 재생성하고 새 전용 SG를 확인한다. 이전 권한을 자동 복원하지 않고 이번 승인 목록에 한해 접근을 복원한다. 새 Primary 주소로 설정과 연결 풀을 갱신하고 [TLS·RBAC](#tls와-rbac-준비), 승인된 경로의 연결 성공과 미승인 경로의 거부를 시험한다.
6. 기존 세션 거부, 재로그인, 제한 카운터 초기값·증가·초과 차단·만료를 확인한 뒤 요청을 재개한다. 장애 중 인증이나 호출 제한이 우회되면 트래픽 재개를 보류한다.
