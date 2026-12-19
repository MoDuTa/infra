# 세션·호출 제한·지자체 상태 참고용 ElastiCache Redis OSS

[환경별 설정](../../README.md#데이터-계층-활성화) · [모의 테스트](tests/redis.tftest.hcl) · [시험일별 종료와 복원](../../../README.md#시험일별-종료와-복원)

## 구현한 구성

demo 신청 사양은 `cache.t4g.micro` 한 대, 51시간에 1.22 USD다. Redis OSS 복제 그룹 한 개를 클러스터 모드 비활성으로 만들고 Primary 1대, Replica 0대로 구성한다. Multi-AZ와 자동 장애 전환은 꺼져 있다. 장애 시 세션·호출 제한 데이터가 소실될 수 있다.

| 모듈 입력 | 기준 |
| --- | --- |
| `environment`, `vpc_id`, `data_subnet_ids` | 환경 루트가 이름, VPC 및 두 AZ의 격리 서브넷을 전달한다. |
| `client_security_group_ids` | 서비스 이름과 승인된 SG ID의 맵. 기본 `{}`이며 지정된 SG에서만 TCP 6379를 허용한다. |
| `eks_cluster_security_group_id` | 환경 EKS의 공용 SG ID. 미사용 시 `null`. 서비스 이름과 무관하게 같은 ID를 수신 규칙 생성 전에 거부한다. |
| `engine_version` | `"7.0"` 또는 `"7.1"` 필수. 7.1은 제안값이다. 승인 후 [버전](https://docs.aws.amazon.com/AmazonElastiCache/latest/dg/engine-versions.html)과 클라이언트 호환성을 확인한다. |
| `node_type` | demo는 신청 사양으로 제한한다. sandbox는 별도 승인 후 `cache.t3.micro` 또는 `cache.t4g.micro`를 명시한다. [지원 유형](https://docs.aws.amazon.com/AmazonElastiCache/latest/dg/CacheNodes.SupportedTypes.html)과 비용을 환경별로 재확인한다. |
| `user_group_id` | 같은 계정·리전에 준비한 Redis OSS 사용자 그룹 한 개. 영문 소문자로 시작하고 소문자·숫자 및 단어 사이의 하이픈으로 최대 40자다. |

환경 출력 `redis`는 `replication_group_id`(예시 `moduta-demo-redis`), `arn`, `primary_endpoint_address`, `port`, `subnet_group_name`, `security_group_id`, `client_security_group_ids`, `transit_encryption_enabled`를 제공한다.

[AWS 생성 API](https://docs.aws.amazon.com/AmazonElastiCache/latest/APIReference/API_CreateReplicationGroup.html)는 자동 장애 전환이 꺼진 상태에서 NumCacheClusters 생략 시 1대, 명시할 때는 2~6대로 설명한다. [Provider 6.25.0](https://github.com/hashicorp/terraform-provider-aws/blob/v6.25.0/internal/service/elasticache/replication_group.go#L616-L656)의 상호 배타적인 인수를 섞지 않고 `num_node_groups = 1`과 `replicas_per_node_group = 0`으로 요청한다. 환경 전용 `redis7` 파라미터 그룹을 연결한다. 실제 Primary 한 대와 복제본 부재는 AWS 승인 후 확인한다.

## TLS와 RBAC 준비

[저장 암호화](https://docs.aws.amazon.com/AmazonElastiCache/latest/dg/at-rest-encryption.html)와 [전송 암호화](https://docs.aws.amazon.com/AmazonElastiCache/latest/dg/in-transit-encryption.html)를 켜고 TLS를 `required`로 설정한다. 추가 KMS 키나 사용자를 생성하지 않는다. 이 모듈은 `user_group_ids`에 승인된 ID만 전달한다. 비밀번호, AUTH 토큰, Secret 값은 Terraform에 전달하지 않는다.

**사용자 그룹 ID만으로 실제 인증 정책의 안전성을 보장할 수 없다.** 인프라·백엔드 담당자가 활성화 전에 다음 사항을 확인한다.

1. [Redis OSS RBAC](https://docs.aws.amazon.com/AmazonElastiCache/latest/dg/Clusters.RBAC.html) 그룹과 사용자를 별도로 준비한다. 사용자 이름이 `default`인 비활성 대체 사용자를 만들어 기본 전권 사용자를 교체한다. 비인증 접근을 허용하거나 모든 키에 전권을 주는 사용자가 남아 있으면 연결하지 않는다.
2. 서비스별 사용자와 허용할 명령·키 패턴을 정한다. 세션 생성·만료·폐기, 활성 조회, 제한 카운터 변경 권한을 분리한다. 다른 서비스와 지자체 키 접근, 전체 삭제와 관리자 명령은 거부한다. 사용자 인증 방식, 주입·회전 절차와 그룹 상태를 확인한 후 ID를 전달한다.
3. 승인된 SG에서 TLS 인증서와 Primary 호스트 이름을 검증한다. 평문 연결, 무인증 요청, 잘못된 인증, 허용 범위 밖의 키·명령이 거부되고 허용한 작업만 성공하는지 확인한다. 미승인 SG의 접속도 차단되어야 한다.
4. 향후 [IAM 인증](https://docs.aws.amazon.com/AmazonElastiCache/latest/dg/auth-iam.html)을 선택하면 전용 역할의 연결 권한, 사용자 이름과 ID 일치, 15분 임시 토큰 갱신, 12시간 연결 제한 전 재인증과 연결 풀 재시도를 검증한다. 현재 워커 역할에는 권한을 추가하지 않는다.

## 용도별 접근 권한

[지자체 상태 정정 사항](https://github.com/MoDuTa/infra/pull/8#discussion_r4974019358)의 F-TNT-13·D-TNT-14에 따라 **Tenant만 지자체 상태를 갱신**한다. 지도 조회는 상태를 참고한다. 대여 여부는 Rental, 이용권 구매 여부는 Billing이 각각 보유한 DB 사본으로 판단한다. 이 용도로 두 서비스에 Redis 접근 권한을 주지 않는다. 대여소 재고, 일반 지도·검색 응답은 저장 대상에서 제외한다.

Account의 F-ACC-20·D-ACC-23과 대여 사전 조회의 책임 구분에 따른 ACL 검증표다. 아래 접두사는 환경별 분리를 설명하는 **예시**다. 정확한 키 형식·명령·TTL 수치와 지도 조회 주체의 실제 사용자 ID는 최신 공통 규격 5장 및 Gateway 명세 원문과 대조한 후 발급한다. 토큰·연락처 원문은 키나 로그에 넣지 않는다. 이 모듈은 사용자나 ACL을 만들지 않는다.

| 데이터 용도 | 소유 서비스 | 읽기 | 쓰기 | TTL 기준 | 키 접두사 예시 | ACL 검증 기준 | 장애 시 대응 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 로그인 세션·버전 | Account | Gateway, Account | Account | 원본 만료 이내, 종료·교체 시 무효화 | `<env>:session:` | Gateway의 생성·수정·삭제 거부 | Account 원본 확인 |
| 로그인 시도 제한 | Gateway | Gateway | Gateway | 로그인 제한 구간 | `<env>:limit:login:` | 신뢰 가능한 IP와 로그인 식별자 기준, 다른 사용자 쓰기 거부 | 증가·만료 실패 시 로그인 차단 |
| 인증번호 요청 제한 | Gateway | Gateway | Gateway | 발급 요청 제한 구간 | `<env>:limit:code:` | 로그인 키와 분리, Account의 이메일·목적별 업무 제한과 별도 검증 | 발급 요청 차단 |
| 대여 사전 조회 횟수 | Gateway | Gateway | Gateway | 사전 조회 제한 구간 | `<env>:limit:rental:` | Rental 직접 변경 거부, 인증용 키와 구분 | 세션 확인 후 별도 장애 시험 |
| 지자체 상태 참고 | Tenant | 지도 조회 주체, Tenant | Tenant | 상태 변경 시 갱신, 유효 기간은 명세 대조 | `<env>:tenant:status:` | 지도 조회의 쓰기 및 타 용도 접근 거부 | 누락·오래된 값을 활성으로 단정하지 않고 Tenant와 대조 |

키별 최소 명령만 허용하고 다른 환경·서비스의 키, 허용 범위 밖의 지자체, 전체 삭제와 관리 명령을 거부한다. 지자체를 바꿔 전역 한도를 우회할 수 없어야 한다. 카운터 증가와 최초 만료 설정의 원자성, 동시 요청과 재시도, 제한 구간 경계에서의 차단·해제를 검증한다.

## 메모리 포화 대응

[AWS Redis OSS 파라미터](https://docs.aws.amazon.com/AmazonElastiCache/latest/dg/ParameterGroups.Engine.html)의 기본 `volatile-lru`는 TTL이 남은 키도 제거할 수 있다. 전용 그룹에 `maxmemory-policy = noeviction`을 지정해 메모리 압박에 따른 축출을 막는다. 정상 TTL 만료나 단일 노드 장애에 따른 손실은 여전히 가능하다. 메모리가 부족하면 추가 할당이 필요한 쓰기가 실패할 수 있다.

1. 메모리 사용률·여유량, 축출·만료 수, 쓰기 오류와 한도 확인 실패율을 함께 관찰한다. 배정된 그룹과 실제 적용값을 대조한다.
2. OOM 오류를 새 카운터나 성공으로 간주하지 않는다. 로그인·인증번호 요청을 차단하고 재시도 폭주를 억제한다. 무차별 키 삭제, 임의 TTL 단축이나 축출 허용으로 복구하지 않는다.
3. 키별 증가 추세, 만료 누락, 비정상 요청을 확인한다. 유입량을 낮추고 원인을 해소한다. 증설은 별도 비용 승인을 받는다. 여유 메모리와 쓰기·만료의 회복, 기존 세션 검증과 제한 초과 차단을 확인한 뒤 트래픽을 복구한다.

## 장애별 연동 시험

Terraform 모의 검사는 파라미터 그룹 연결, TLS·저장 암호화, RBAC 그룹 ID와 노드 구성을 확인한다. 아래는 **실제 Gateway·Account·Tenant 및 클라이언트 연동 시험 대기 항목**이다. Gateway 명세 원문 확인 전에는 대여 사전 조회 장애의 허용 여부와 응답 코드를 확정하지 않는다.

| 장애 주입 | 기대 동작과 검증 방법 |
| --- | --- |
| Redis 전체 장애 | 연결을 끊고 세션 검증과 요청 한도를 각각 시험한다. Account 원본 검증에 성공해도 인증 요청의 한도 검사를 건너뛰지 않는다. 지도 상태 누락이 대여·구매 판정을 바꾸지 않아야 한다. |
| 로그인 세션 조회 실패 | 유효한 토큰으로 키 누락·TTL 소진·시간 초과를 재현한다. Gateway가 F-ACC-20으로 원본 세션 ID·버전·활성을 확인해야 한다. 최신 상태의 재기록은 Account가 하며 과거 버전으로 덮어쓰지 않는다. |
| 로그인 세션 만료 | 원본 만료·로그아웃·교체 또는 토큰 만료 시 이전 세션을 거부한다. Redis에 값이 남아도 만료된 자격을 되살리지 않는다. |
| Account 원본 검증 실패 | 원본이 무효이면 거부한다. 확인 불능·시간 초과는 일시 오류로 차단하고 보호 API로 전달하지 않는다. |
| 로그인 한도 카운터 장애 | 증가 실패·시간 초과·만료 설정 실패를 주입하고 로그인 요청이 처리되지 않는지 확인한다. |
| 인증번호 한도 카운터 장애 | 같은 실패를 주입하고 발급·발송이 일어나지 않는지 확인한다. Account의 업무 제한으로 대체하지 않는다. |
| 메모리 부족 쓰기 실패 | 여유 공간을 소진해 증가 오류를 유도한다. TTL이 남은 키의 축출 여부, 두 인증 경로의 차단, 세션 쓰기 실패 시 원본과의 정합성 및 복구 후 재시도를 확인한다. |
| 세션 검증을 통과한 대여 사전 조회 | 사전 조회 카운터만 실패시켜 전달·거부 결과를 기록하고 Gateway 명세와 대조한다. 미검증 세션이 이 경로로 진입하거나 실제 대여 승인으로 확대되지 않아야 한다. |
| Redis 초기화 후 재개 | 종료한 세션의 거부와 재로그인, Tenant 상태 재구성, 카운터의 증가·한도 초과·만료를 확인한다. 유실된 제한 구간의 안전을 확인할 때까지 인증 요청을 재개하지 않는다. |

## 시험 종료와 재개

RDS의 임시 정지와 달리 노드 기반 Redis는 유지하거나 [삭제 후 재생성](https://docs.aws.amazon.com/AmazonElastiCache/latest/dg/Clusters.Delete.html)한다. 이 모듈은 자동 백업이나 최종 스냅샷을 설정하지 않는다.

1. **보존 시험**에서는 기존 입력을 유지하고 세션과 제한 구간의 경과 시간을 기록한다. TTL은 계속 진행된다. 시험 공백 전체를 유지하면 노드 149시간이 추가될 수 있다. 연속성 시험 범위, 장애 대책과 비용을 먼저 승인받는다.
2. **초기화 시험**에서는 새 요청을 막고 Account 원본에서 시험 세션을 먼저 종료한다. 발생한 이벤트를 대조한 뒤 서비스와 연결을 내린다. 보존해야 할 세션·카운터가 남으면 삭제를 멈춘다.
3. 승인을 받은 뒤 해당 환경의 나머지 입력은 유지하고 `redis = null`로 바꾼 별도 삭제 계획을 검토한다. 복제 그룹과 전용 자원만 제거되는지 확인한다. 기존 사용자 그룹은 외부에서 관리한다. 같은 환경의 Terraform 상태를 통해 삭제 결과를 반영하고 콘솔에서 별도로 삭제하거나 상태를 임의로 지우지 않는다.
4. 다음 시험 전에 동일한 환경·상태에 승인된 입력을 복원해 재생성한다. 실제 자원과 상태가 다르면 원인을 먼저 대조한다. 새 Primary 주소로 설정과 연결 풀을 갱신하고 TLS·RBAC를 다시 시험한다.
5. 기존 세션 거부, 재로그인, 제한 카운터 초기값·증가·초과 차단·만료를 확인한 뒤 요청을 재개한다. 장애 중 인증이나 호출 제한이 우회되면 트래픽 재개를 보류한다.
