# 세션과 호출 제한용 ElastiCache Redis OSS

[환경별 설정](../../README.md#데이터-계층-활성화) · [모의 테스트](tests/redis.tftest.hcl) · [시험일별 종료와 복원](../../../README.md#시험일별-종료와-복원)

## 구현한 구성

demo 신청 사양은 `cache.t4g.micro` 한 대, 51시간에 1.22 USD다. Redis OSS 복제 그룹 한 개를 클러스터 모드 비활성으로 만들고 Primary 1대, Replica 0대로 구성한다. Multi-AZ와 자동 장애 전환은 꺼져 있다. 장애 시 세션·호출 제한 데이터가 소실될 수 있다.

| 모듈 입력 | 기준 |
| --- | --- |
| `environment`, `vpc_id`, `data_subnet_ids` | 환경 루트가 이름, VPC 및 두 AZ의 격리 서브넷을 전달한다. |
| `client_security_group_ids` | 서비스 이름과 승인된 SG ID의 맵. 기본 `{}`이며 지정된 SG에서만 TCP 6379를 허용한다. |
| `engine_version` | `"7.0"` 또는 `"7.1"` 필수. 7.1은 제안값이다. 승인 후 [버전](https://docs.aws.amazon.com/AmazonElastiCache/latest/dg/engine-versions.html)과 클라이언트 호환성을 확인한다. |
| `node_type` | demo는 신청 사양으로 제한한다. sandbox는 별도 승인 후 `cache.t3.micro` 또는 `cache.t4g.micro`를 명시한다. [지원 유형](https://docs.aws.amazon.com/AmazonElastiCache/latest/dg/CacheNodes.SupportedTypes.html)과 비용을 환경별로 재확인한다. |
| `user_group_id` | 같은 계정·리전에 준비한 Redis OSS 사용자 그룹 한 개. 영문 소문자로 시작하고 소문자·숫자 및 단어 사이의 하이픈으로 최대 40자다. |

환경 출력 `redis`는 `replication_group_id`(예시 `moduta-demo-redis`), `arn`, `primary_endpoint_address`, `port`, `subnet_group_name`, `security_group_id`, `client_security_group_ids`, `transit_encryption_enabled`를 제공한다.

[AWS 생성 API](https://docs.aws.amazon.com/AmazonElastiCache/latest/APIReference/API_CreateReplicationGroup.html)는 자동 장애 전환이 꺼진 상태에서 NumCacheClusters 생략 시 1대, 명시할 때는 2~6대로 설명한다. [Provider 6.25.0](https://github.com/hashicorp/terraform-provider-aws/blob/v6.25.0/internal/service/elasticache/replication_group.go#L616-L656)의 상호 배타적인 인수를 섞지 않고 `num_node_groups = 1`과 `replicas_per_node_group = 0`으로 요청한다. [default.redis7](https://docs.aws.amazon.com/AmazonElastiCache/latest/dg/ParameterGroups.Engine.html)을 사용하며 실제 Primary 한 대와 복제본 부재는 AWS 승인 후 확인한다.

## TLS와 RBAC 준비

[저장 암호화](https://docs.aws.amazon.com/AmazonElastiCache/latest/dg/at-rest-encryption.html)와 [전송 암호화](https://docs.aws.amazon.com/AmazonElastiCache/latest/dg/in-transit-encryption.html)를 켜고 TLS를 `required`로 설정한다. 추가 KMS 키나 사용자를 생성하지 않는다. 이 모듈은 `user_group_ids`에 승인된 ID만 전달한다. 비밀번호, AUTH 토큰, Secret 값은 Terraform에 전달하지 않는다.

**사용자 그룹 ID만으로 실제 인증 정책의 안전성을 보장할 수 없다.** 인프라·백엔드 담당자가 활성화 전에 다음 사항을 확인한다.

1. [Redis OSS RBAC](https://docs.aws.amazon.com/AmazonElastiCache/latest/dg/Clusters.RBAC.html) 그룹과 사용자를 별도로 준비한다. 사용자 이름이 `default`인 비활성 대체 사용자를 만들어 기본 전권 사용자를 교체한다. 비인증 접근을 허용하거나 모든 키에 전권을 주는 사용자가 남아 있으면 연결하지 않는다.
2. 서비스별 사용자와 허용할 명령·키 패턴을 정한다. 세션 생성·만료·폐기, 활성 조회, 제한 카운터 변경 권한을 분리한다. 다른 서비스와 지자체 키 접근, 전체 삭제와 관리자 명령은 거부한다. 사용자 인증 방식, 주입·회전 절차와 그룹 상태를 확인한 후 ID를 전달한다.
3. 승인된 SG에서 TLS 인증서와 Primary 호스트 이름을 검증한다. 평문 연결, 무인증 요청, 잘못된 인증, 허용 범위 밖의 키·명령이 거부되고 허용한 작업만 성공하는지 확인한다. 미승인 SG의 접속도 차단되어야 한다.
4. 향후 [IAM 인증](https://docs.aws.amazon.com/AmazonElastiCache/latest/dg/auth-iam.html)을 선택하면 전용 역할의 연결 권한, 사용자 이름과 ID 일치, 15분 임시 토큰 갱신, 12시간 연결 제한 전 재인증과 연결 풀 재시도를 검증한다. 현재 워커 역할에는 권한을 추가하지 않는다.

## 세션과 호출 제한 설계

- 로그인 세션 저장, 활성 세션 확인, API 호출 횟수와 로그인·인증번호 요청 제한에 사용한다. 지자체 활성 상태, 대여소 정보, 공개 지도와 검색 응답 캐시는 협의 대상이다.
- 키 규칙 후보는 `<환경>:<서비스>:<지자체 또는 중앙>:<용도>:<불투명 식별자>`다. 원본 토큰·연락처를 키에 넣지 않는다. 접두사와 ACL을 함께 검증하고 전역 제한이 지자체 키 변경으로 우회되지 않게 한다.
- 세션 TTL은 Account의 원본 만료·폐기 기준과 대조한다. 로그아웃·강제 종료 시 원본 상태와 Redis를 함께 무효화한다. 제한 카운터 증가와 만료 설정은 원자성을 검증한다. 만료 시간, 제한 구간과 임계치는 백엔드팀이 확정한다.
- 키 접두사만으로 메모리와 축출 범위가 분리되지는 않는다. 메모리, evictions, 만료와 쓰기 실패를 측정한다. 일반 캐시로 세션·카운터가 제거될 위험과 축출을 막을 때의 쓰기 실패를 비교한다. 정책과 용량을 검증하기 전에는 일반 캐시를 섞지 않는다. 물리적 분리는 비용 승인 후 검토한다.
- Redis 장애나 세션 누락 시 Account 원본에서 활성 상태와 권한을 확인한다. 검증할 수 없으면 접근을 거절한다. 제한 상태가 유실되면 승인된 대체 제한 수단을 사용하거나 요청을 차단한다. 조회 오류를 새 제한 구간이나 인증 성공으로 처리하지 않는다.

## 시험 종료와 재개

RDS의 임시 정지와 달리 노드 기반 Redis는 유지하거나 [삭제 후 재생성](https://docs.aws.amazon.com/AmazonElastiCache/latest/dg/Clusters.Delete.html)한다. 이 모듈은 자동 백업이나 최종 스냅샷을 설정하지 않는다.

1. **보존 시험**에서는 기존 입력을 유지하고 세션과 제한 구간의 경과 시간을 기록한다. TTL은 계속 진행된다. 시험 공백 전체를 유지하면 노드 149시간이 추가될 수 있다. 연속성 시험 범위, 장애 대책과 비용을 먼저 승인받는다.
2. **초기화 시험**에서는 새 요청을 막고 Account 원본에서 시험 세션을 먼저 종료한다. 발생한 이벤트를 대조한 뒤 서비스와 연결을 내린다. 보존해야 할 세션·카운터가 남으면 삭제를 멈춘다.
3. 승인을 받은 뒤 해당 환경의 나머지 입력은 유지하고 `redis = null`로 바꾼 별도 삭제 계획을 검토한다. 복제 그룹과 전용 자원만 제거되는지 확인한다. 기존 사용자 그룹은 외부에서 관리한다. 같은 환경의 Terraform 상태를 통해 삭제 결과를 반영하고 콘솔에서 별도로 삭제하거나 상태를 임의로 지우지 않는다.
4. 다음 시험 전에 동일한 환경·상태에 승인된 입력을 복원해 재생성한다. 실제 자원과 상태가 다르면 원인을 먼저 대조한다. 새 Primary 주소로 설정과 연결 풀을 갱신하고 TLS·RBAC를 다시 시험한다.
5. 기존 세션 거부, 재로그인, 제한 카운터 초기값·증가·초과 차단·만료를 확인한 뒤 요청을 재개한다. 장애 중 인증이나 호출 제한이 우회되면 트래픽 재개를 보류한다.
