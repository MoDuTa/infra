# 업무 데이터용 RDS PostgreSQL

[환경별 설정](../../README.md#데이터-계층-활성화) · [모의 테스트](tests/rds.tftest.hcl) · [시험일별 종료와 복원](../../../README.md#시험일별-종료와-복원)

## 구현한 구성

활성화한 환경에서 중앙·서울·대전이 PostgreSQL 인스턴스 **한 대**를 공유한다. demo의 [v0.45 공개 견적](../../../README.md#비용-관리)은 `db.t4g.medium`, Single-AZ, 72시간 기준 세전 13.89 USD다. 견적은 gp2, [Terraform 구성](main.tf)은 gp3 50GiB다. 배포 전 [스토리지 유형](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/CHAP_Storage.html)과 요금 차이를 확인하고 사용 승인을 받는다. 자동 용량 확장과 유료 추가 모니터링은 껐다. Read Replica, RDS Proxy, 별도 KMS 키는 만들지 않는다.

| 모듈 입력 | 기준 |
| --- | --- |
| `environment`, `vpc_id`, `data_subnet_ids` | 환경 루트가 이름, VPC 및 서로 다른 AZ의 데이터 서브넷 두 개를 전달한다. |
| `client_security_group_ids` | 애플리케이션 이름과 승인된 SG ID의 맵. 기본 `{}`이며 지정한 SG에서만 TCP 5432를 허용한다. |
| `eks_cluster_security_group_id` | 환경 EKS의 공용 SG ID. 미사용 시 `null`. 서비스 이름과 무관하게 같은 ID를 수신 규칙 생성 전에 거부한다. |
| `engine_version` | 필수 메이저 문자열 `"16"` 또는 `"17"`. 16은 호환성 확인을 위한 제안이다. |
| `instance_class`, `allocated_storage` | demo는 신청값으로 제한한다. sandbox는 별도 승인 후 `db.t3.micro` 또는 `db.t4g.micro/small/medium` 중 한 유형과 20~50GiB 정수 용량을 입력한다. |
| `backup_retention_period` | 자동 백업 1~35일. 기본 7일은 시험용 제안이다. |
| `maintenance_window` | 선택 입력. UTC 기준 `sun:22:00-sun:23:00`처럼 30분~23시간 30분을 지정한다. 생략하면 RDS가 선택한다. |
| `snapshot_generation` | 기본 1인 양의 정수. DB만 교체하거나 복원한 뒤 다음 삭제 전에 회차를 올려 최종 스냅샷 이름을 갱신한다. |
| `deletion_protection` | 기본 `true`. 승인받은 최종 폐기 준비 단계에서만 해제한다. |

환경 출력 `rds`에는 `identifier`(예시 `moduta-demo-postgres`), `arn`, `address`, `port`, `db_name`, `security_group_id`, `db_subnet_group_name`과 `client_security_group_ids`만 있다. 두 서브넷은 배치 후보이며 동기 복제나 자동 장애 전환을 제공하지 않는다. 공인 접근을 끄고 전용 SG를 사용한다.

### 백업과 유지보수 시간

`backup_window`는 지정하지 않는다. [RDS가 배정하는 일일 30분](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_ManagingAutomatedBackups.html)은 서울 13:00~21:00, 시드니 12:00~20:00 UTC 중 일부다. Terraform은 명시한 주간 유지보수 구간을 제외하고 이 범위에 **연속 30분 이상** 남아야 허용한다. 예를 들어 서울 일요일 13:15~20:45는 양쪽에 15분씩만 남아 차단한다. 13:30~21:00은 30분이 남아 후보 조건을 만족한다.

기존 DB는 아래 검사에서 **실제 배정된** `before.backup_window`와 변경할 `after.maintenance_window`를 비교한다. 계획에 새 백업 시간이 있으면 함께 대조한다. UTC 자정과 일요일에서 월요일로 넘어가는 구간을 포함하며 끝과 시작이 맞닿는 경우는 허용한다. [중복 금지 기준](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_UpgradeDBInstance.Maintenance.html)에 맞춰 첫 배정 후 실제 두 시간을 재확인한다. 유지보수 시간 생략 시 AWS가 선택한다. 백업이 구간보다 길어질 수 있으므로 시험 일정과도 간격을 둔다.

### 배포 전 필수 변경 검사

신규 생성은 sandbox 20~50GiB 정수, demo 50GiB만 허용한다. 자동 확장은 꺼 둔다. 기존 DB는 같은 용량을 유지하거나 상한 내에서 **기존 용량의 10% 이상** 증설한다. [AWS의 소폭 증설 올림](https://docs.aws.amazon.com/AmazonRDS/latest/APIReference/API_ModifyDBInstance.html) 때문에 20→21, 49→50GiB는 거부한다. 20→22, 40→44GiB는 허용한다. 축소도 거부한다.

AWS 승인 후 배포 담당자는 매번 해당 환경에서 최신 상태를 반영한 전체 저장 계획을 준비한다. 대상 한정 계획이나 상태 파일을 쓰지 않는다. 저장소 루트에서 `PLAN_PATH`를 검토할 계획의 절대 경로로 지정하고 아래 검사를 실행한다. sandbox에서는 경로와 `--environment`를 모두 sandbox에 맞춘다. 민감 정보가 포함될 수 있으므로 계획을 보호하고 JSON을 파일·로그·PR에 남기지 않는다.

```sh
set -o pipefail
terraform -chdir=terraform/environments/demo show -json "$PLAN_PATH" |
  python3 -B scripts/check_rds_changes.py --environment demo
```

- 일반 배포에서는 파이프라인 전체가 성공해야 **동일한 저장 계획**을 승인 대상으로 넘긴다. 계획이 바뀌면 다시 검사한다. 이 검사는 배포 절차의 필수 단계이며 Terraform이나 CI가 자동 실행하지 않는다.
- [검사기](../../../scripts/check_rds_changes.py) 종료 코드 1은 정책 위반 또는 별도 승인 대상이다. DB 교체·삭제는 일반 배포를 중단하고 아래 회차·복구·폐기 절차에 따라 별도 심사한다. 2는 불완전한 입력이나 미확정 용량·시간을 뜻한다. 원인 확인 후 전체 계획을 다시 준비한다.
- 로컬 전체 검사는 [합성 JSON 회귀 테스트](../../../scripts/test_rds_changes.py)만 실행한다. 실제 계획 검사와 AWS 검증은 승인 후 수행한다.

## 버전과 TLS

- [RDS 지원 일정](https://docs.aws.amazon.com/AmazonRDS/latest/PostgreSQLReleaseNotes/postgresql-release-calendar.html)상 16과 17은 2027년 1월에 표준 지원 대상이다. [클래스별 지원표](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/Concepts.DBInstanceClass.Support.html)와 실제 리전별 제공 버전, JDBC 드라이버, 확장 및 마이그레이션 도구 호환성을 승인 후 대조한다. 메이저만 요청하므로 실제 선택된 마이너 버전을 기록한다.
- 자동 마이너 업그레이드는 허용하고 메이저 변경은 차단한다. [Extended Support 가입](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/extended-support-creating-db-instance.html)을 끈다. 표준 지원 종료 후 생성 거절이나 강제 업그레이드 위험이 있으므로 종료 전에 복원본으로 업그레이드를 검증한다.
- 엔진 값으로 `postgres16` 또는 `postgres17` 패밀리를 파생한다. 전용 파라미터 그룹에서 [rds.force_ssl](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/PostgreSQL.Concepts.General.SSL.html)을 1로 설정한다. 변경은 재기동 대기 방식이다. 적용 상태와 재기동 필요 여부를 확인한 뒤 평문 연결 거부를 시험한다.
- 클라이언트는 최신 RDS CA 번들을 신뢰 저장소에 배포하고 `sslmode=verify-full`로 인증서 체인과 `address`의 원본 DNS 이름을 모두 검증한다. 잘못된 CA와 다른 호스트 이름으로 연결 실패를 확인하고 인증서 교체 전에 새 번들을 배포한다.

## 인증과 데이터 분리 설계

초기 DB 이름은 `moduta`, 복구·초기 설정용 관리자는 `modutaadmin`이다. [RDS 관리형 암호](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/rds-secrets-manager.html)를 사용한다. Terraform은 암호나 Secret 값을 입력·조회·출력하지 않는다. 상태에는 리소스와 Secret 메타데이터가 남을 수 있으므로 기존 암호화와 접근 제한을 유지한다. 구축 역할의 `kms:DescribeKey`, `secretsmanager:CreateSecret`, `secretsmanager:TagResource` 등 필수 권한을 확인한다. Secret 보관과 API 사용 비용을 별도로 산정한다.

### 계정 발급과 권한 시험 기준

[PR #12의 PostgreSQL 추가 리뷰](https://github.com/MoDuTa/infra/pull/12#discussion_r4986641061)에서 팀원이 공통 API·DB 규격 5장과 7.1을 대조해 확인한 기준이다. PostgreSQL 인스턴스 한 대를 공유하며 중앙은 서비스별, 지역은 지자체별·서비스별로 스키마와 실행 계정을 분리한다.

| 구분 | 스키마 형식 | 스키마 예시 | 실행 계정의 접근 범위 |
| --- | --- | --- | --- |
| 중앙 Account | `central_{서비스}` | `central_account` | 중앙 Account 스키마만 |
| 중앙 Billing | `central_{서비스}` | `central_billing` | 중앙 Billing 스키마만 |
| 서울 Rental | `r{지자체 번호}_{서비스}` | `r101_rental` | 서울 Rental 스키마만 |
| 대전 Rental | `r{지자체 번호}_{서비스}` | `r202_rental` | 대전 Rental 스키마만 |

위 지자체 번호와 서비스 식별자는 구조를 설명하기 위한 예시다. 실제 식별자와 계정 이름은 지정하지 않았다. 같은 Rental 서비스도 서울과 대전에 서로 다른 실행 계정을 발급한다.

- **실행 계정**은 자기 서비스의 해당 스키마에서 필요한 조회·변경만 허용한다. 다른 스키마의 직접 조회·JOIN·수정을 금지한다. 자기 스키마에서도 구조 변경(DDL)과 권한 위임을 허용하지 않는다. 기본 권한과 상속 역할도 확인한다.
- **마이그레이션 계정**은 대상 스키마의 구조 변경과 이력 기록에 필요한 권한만 갖는다. 실행 계정과 자격 증명을 분리하고 일반 업무 Pod에 배포하지 않는다.
- **관리자**는 초기 설정, 권한 발급과 승인된 복구에만 사용한다. 일반 서비스와 정기 마이그레이션에 관리자 Secret을 공유하지 않는다. 워커 IAM에 Secret 읽기 권한을 추가하지 않는다.

### 중앙과 지역 데이터 격리

공통 기준은 **PostgreSQL 행 수준 보안(RLS) 미사용**이다. 중앙 테이블의 지자체별 데이터에 `tenant_id`를 둔다. 지자체 관리자 요청에서 애플리케이션은 Gateway가 검증한 소속 지자체를 `tenant_id` 조회·변경 조건에 적용한다. 클라이언트가 보낸 지자체 번호만 신뢰하지 않는다. 지역 데이터는 지자체별 서비스 스키마로 분리한다. 중앙 관리자는 승인된 업무와 권한 범위에서만 조회한다.

**백엔드 문서 정리 사항** — Account 개별 명세에는 RLS를 함께 사용한다는 문구가 남아 있다. 인프라 운영과 권한 시험에는 공통 규격의 RLS 미사용 기준을 적용한다. 문구 불일치는 백엔드팀에서 정리한다.

아래 시험은 실제 계정 발급과 애플리케이션 연동 후 진행한다. 백업 시점과 복원 후의 권한을 대조하고 같은 시험을 반복한다.

| 검증 대상 | 시험 방법과 기대 결과 |
| --- | --- |
| 지자체 관리자 | 서울 계정으로 대전 데이터 조회·변경, 대전 계정으로 서울 데이터 조회·변경을 각각 시도한다. 네 경우 모두 데이터가 반환되거나 변경되지 않아야 한다. |
| 중앙 요청 조건 | 소속 정보 누락·요청 대상 변조를 시험한다. 중앙 조회·변경 경로에서 `tenant_id` 조건을 빠뜨린 경우를 테스트가 검출하는지 확인한다. |
| 실행 계정 | 다른 서비스 스키마의 직접 조회·JOIN·수정과 다른 지자체의 동일 서비스 스키마 접근이 거부되는지 양방향으로 시험한다. 실행 계정의 DDL도 거부돼야 한다. |
| 중앙 관리자 | 승인된 조회의 성공과 업무·권한 범위를 벗어난 조회의 거부를 함께 확인한다. |
| 연결 풀 | 같은 연결을 서울·대전·소속 누락 요청에 차례로 재사용해 이전 요청의 지자체 정보나 데이터가 노출되지 않는지 확인한다. |

반납 이력과 Outbox 이벤트는 같은 PostgreSQL 트랜잭션에 저장한다. 커밋 후 발행하고 Kafka 장애 시 재시도한다. 중복 이벤트 소비로 마일리지가 중복 적립되지 않아야 한다.

### Flyway 마이그레이션

테이블 변경은 **Flyway**로 관리하고 서비스별 변경 이력을 유지한다. 동일한 지역 서비스의 마이그레이션은 모든 지자체의 해당 서비스 스키마에 동일하게 적용한다. 배포 전후 서비스별 이력과 각 지자체 스키마의 적용 버전을 비교하고 신규 테이블·시퀀스 권한도 재검증한다.

일부 지자체에서 실패하면 후속 배포를 보류한다. 성공·실패한 스키마, 마지막 적용 버전과 부분 변경 여부를 확인한 뒤 복구 및 재실행 기준을 검토한다. 재실행 후에는 모든 대상의 버전과 권한을 다시 대조한다. 이 Terraform 모듈은 SQL 실행, 스키마·계정 생성이나 Flyway 설치·실행을 수행하지 않는다.

### 추가 운영 협의

- Flyway 실행 주체, 동시 실행 방지 방법, 실패 시 복구 절차와 재실행 조건을 정한다.
- 서비스별 DB 자격 증명 주입·교체 방식과 최대 동시 연결 수를 협의한다. **Pod당 DB 연결 5개는 초기 제안값**이다. HikariCP 연결 풀 크기는 부하 시험 후 확정한다.
- 서비스별 최대 동시 Pod 수에 Pod당 각 풀의 `maximumPoolSize` 합계를 곱해 전체 서비스를 합산한다. HPA 상한, 롤링 업데이트 중 중첩, Outbox 발행기, 배치·마이그레이션과 운영 여유를 포함한다. 예약 연결을 제외한 실제 `max_connections` 안에서 대기 시간과 타임아웃을 검증한다.

## 일일 정지와 복원

**`rds = null`이나 입력 제거는 삭제 계획을 만든다. 일일 정지에는 기존 Terraform 구성을 그대로 둔다.**

시험 종료 시 새 요청·예약 작업을 막고 트랜잭션, 미발행 Outbox와 소비 결과를 대조한다. 업무 Pod와 연결 풀을 내린 뒤 운영자 승인을 받아 [RDS 임시 정지](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_StopInstance.html)를 수행하고 정지 시각과 상태를 기록한다. 정지 중에도 스토리지·백업·스냅샷 비용이 남고 연속 7일 후 자동 기동된다.

첫 시험이 끝나는 2026년 12월 29일 18시부터 2027년 1월 6일 09시까지는 **183시간**이다. 18시 정지 완료를 가정하면 1월 5일 18시에 168시간이 지나 다음 시험보다 15시간 먼저 자동 기동될 수 있다. 조기 사용을 신청할 때 실제 정지 시각 기준으로 기동 예정 시각과 추가 가동 비용, 상태 확인 담당자를 정하고 승인 범위를 확인한다. 다음 시험 전에는 현재 상태부터 확인하고 정지 중일 때만 승인 후 기동한다. 가용 상태, TLS, 백업 시점, Outbox와 연결 풀을 검증하고 트래픽을 재개한다.

## 최종 스냅샷 회차

최종 이름은 `moduta-<환경>-postgres-final-<terraform_data ID>`다. 모듈을 완전히 폐기하고 재구축하면 새 ID가 생긴다. **DB만 교체하거나 복원하면 기존 ID가 유지될 수 있다.** 이미 사용한 이름은 [다음 삭제를 실패시킬 수 있다](https://docs.aws.amazon.com/AmazonRDS/latest/APIReference/API_DeleteDBInstance.html).

1. 교체 전에는 기존 DB에 저장된 최종 이름이 미사용인지 확인한다. 단독 교체·복원 직후에는 새 DB를 Terraform 관리 대상으로 확인하고 다음 삭제에 사용할 이름을 갱신한다. 삭제 보호는 유지한다.
2. 해당 환경의 다른 입력을 유지하고 `rds.snapshot_generation`만 다음 회차로 올린다. 예를 들어 첫 갱신에는 2를 지정한다. [triggers_replace](https://developer.hashicorp.com/terraform/language/resources/terraform-data)를 통해 내장 리소스의 ID를 바꾼다. 같은 회차를 유지하면 이름도 유지된다. 과거 입력으로 되돌리거나 생략하지 않는다.
3. 내장 리소스 교체와 DB의 `final_snapshot_identifier` 갱신만 있는 별도 계획을 검토한다. DB 교체·삭제가 포함되면 중단한다. [Provider 6.25.0은 삭제 시 저장된 이름을 읽으므로](https://github.com/hashicorp/terraform-provider-aws/blob/v6.25.0/internal/service/rds/instance.go#L2351-L2364) 이름 갱신을 먼저 승인·반영한다.
4. 상태에 저장된 새 이름이 해당 계정·리전에서 미사용인지 대조하고 회차를 기록한다. 충돌하면 다시 회차를 올린다. 기존 스냅샷을 지우거나 최종 스냅샷 생성을 건너뛰지 않는다.

## 최종 폐기와 복구

**모든 역할에서 RDS 접근을 회수하고 결과를 확인할 때까지 삭제 보호를 유지한다.** 한 역할이라도 `rds`를 요청하면 보호 해제는 가능하지만 [입력 검증](../node-access/main.tf)이 다음 `rds = null` 계획을 거부한다. 이때 DB와 수신 규칙이 보호 없이 남는다.

각 변경은 별도 전체 저장 계획으로 검토한다. 매번 [RDS 변경 검사](#배포-전-필수-변경-검사)와 [노드 SG 참조 검사](../node-access/README.md#적용-전-노드-sg-참조-검사)를 거쳐 승인한 동일 계획만 적용한다. 노드 SG 검사 파이프라인은 폐기 때도 반드시 성공해야 한다(코드 0).

### 삭제 보호를 유지한 채 접근 회수

1. **사전 점검** — 서비스 쓰기와 예약 작업을 중단한다. DB 연결·진행 중인 트랜잭션·미처리 이벤트와 Outbox를 대조한다. 백업 보존 기간과 최근 복구 가능 시점, 기존 스냅샷을 확인한다. 격리된 복원본에서 업무 데이터와 Outbox의 일관성을 검증하고 누락이 있으면 폐기를 보류한다.
2. **회수** — RDS를 활성 상태로 두고 [노드 접근 회수 절차](../node-access/README.md#승인-후-추가회수와-복구)에 따라 `node_data_access`의 모든 역할에서 `rds`만 뺀다. 마지막 대상이어도 역할 키와 빈 집합을 남긴다. 아래 예시처럼 다른 목적지와 기존 노드 전용 SG를 유지하고 승인된 수동 SG 입력도 보존한다. RDS의 노드용 수신 규칙만 제거하는 계획을 별도 승인·적용한다. 워커 교체나 SG 삭제가 섞이면 중단한다.

   | 역할 | 회수 전 | 회수 후 |
   | --- | --- | --- |
   | `central` | `["rds", "redis", "kafka"]` | `["redis", "kafka"]` |
   | `seoul` | `["rds", "redis"]` | `["redis"]` |
   | `daejeon` | `["rds"]` | `[]` |

3. **검증** — 실제 RDS SG의 TCP 5432 수신 규칙 전체를 승인 목록과 대조한다. 모든 역할의 자동 규칙이 사라지고 승인된 수동 규칙만 남았는지, Redis·Kafka 접근이 유지되는지 확인한다. 기존 DB 연결 풀을 정리한 뒤 회수한 각 노드에서 신규 연결이 차단되는지 시험한다. 실제 송신 ENI의 다른 SG와 수동 규칙을 통한 우회 경로도 따로 확인한다. 기존에 노드 허용이 없던 경우에도 검증하며 결과가 다르거나 확인할 수 없으면 보호를 해제하지 않는다.

### 삭제 보호 해제와 최종 폐기

1. **보호 해제** — 회수 검증을 마친 뒤 [최종 스냅샷 회차](#최종-스냅샷-회차)를 대조하고 이름이 미사용인지 확인한다. 이름 갱신이 필요하면 보호를 유지한 채 별도 반영한다. 최종 폐기 승인을 받고 기존 RDS 입력 중 `deletion_protection = false`만 변경한다. 별도 전체 계획을 검토·승인·적용한 뒤 실제 DB의 보호 해제를 확인한다.
2. **삭제 심사** — `skip_final_snapshot = false`와 저장된 최종 이름의 미사용 여부를 다시 확인한다. `rds = null` 또는 해당 입력 제거로 새 삭제 계획을 만든다. 대상 DB와 해당 모듈의 부속 자원 폐기 외에 다른 변경이나 교체가 섞이면 중단한다.
3. **별도 승인** — [RDS 검사기](../../../scripts/check_rds_changes.py)가 삭제로 코드 1을 반환하면 일반 배포를 중단한다. 전체 계획의 JSON 변환이 성공하고 대상 DB의 단순 삭제(`["delete"]`)만이 차단 사유임을 확인한 경우에만 해당 계획을 별도 폐기 심사에 올린다. DB 교체, 다른 정책 위반, 코드 2 또는 변환 실패에는 이 절차를 적용하지 않는다.
4. **완료 확인** — 별도 승인된 계획을 적용하고 [최종 스냅샷 생성과 DB 삭제](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_DeleteInstance.html) 완료를 확인한다. [Provider 6.25.0](https://github.com/hashicorp/terraform-provider-aws/blob/v6.25.0/website/docs/r/db_instance.html.markdown)의 기본값에 따라 삭제 시 자동 백업은 제거된다. 최종·수동 스냅샷과 별도 보존 백업의 소유자, 만료일, 잔존 비용을 확인한다.

### 보호 해제 후 중단과 복구

삭제 계획 실패, 최종 스냅샷 이름 충돌, 추가 승인 거부·폐기 취소, 예상 밖의 자원 변경, 접근 회수 결과 불일치 또는 실제 삭제 실패 시 삭제를 재시도하지 않는다. 먼저 실제 DB와 스냅샷 상태를 확인한다. 상태가 불분명하거나 일시적으로 변경할 수 없으면 변경을 보류하고 상태를 다시 확인한다.

- **기존 DB가 남아 있고 변경 가능** — 접근 회수를 유지하고 최신 회차를 포함한 기존 RDS 구성을 유지하거나 복원한다. 해당 DB에 `deletion_protection = true`만 반영하는 별도 계획을 검토·승인·적용한다. 재생성·교체가 섞이면 중단한다. 실제 보호 복구를 확인한 다음 이름 충돌은 별도 회차 갱신으로 해소하고 폐기 재개 시 사전 점검부터 반복한다.
- **삭제 진행 중이거나 삭제 완료** — 삭제 진행 상태와 복구 가능한 스냅샷을 확인한다. 원본에 보호 설정을 다시 적용하지 않는다. 복구가 필요하면 아래 [스냅샷 복원 절차](#postgresql-복원-후-인증과-접속-확인)를 따른다.
- **서비스 재개** — 회수한 권한은 자동으로 복원하지 않는다. 서비스 재개가 승인된 경우에만 필요한 역할과 목적지를 다시 검토·승인하고 접근을 복원한 뒤 연결을 검증한다.

### PostgreSQL 복원 후 인증과 접속 확인

1. [스냅샷 복원](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_RestoreFromSnapshot.html)으로 새 인스턴스를 만들고 트래픽을 닫아 둔다. 사설 서브넷, 전용 SG, 삭제 보호, 저장 암호화와 TLS 파라미터를 확인한다.
2. 원본 DB 삭제 시 RDS 관리형 관리자 Secret과 메타데이터도 삭제된다. [복원 요청에서 관리형 암호를 직접 지정하는 기능](https://docs.aws.amazon.com/AmazonRDS/latest/APIReference/API_RestoreDBInstanceFromDBSnapshot.html)은 Oracle 전용이다. PostgreSQL은 복원 후 [인스턴스 변경](https://docs.aws.amazon.com/AmazonRDS/latest/APIReference/API_ModifyDBInstance.html)으로 관리형 암호를 활성화하고 Terraform의 `manage_master_user_password = true`와 일치시킨다.
3. 복원본의 `MasterUserSecret.SecretArn`과 활성 상태를 메타데이터에서 확인하고 승인된 관리자 복구 경로에 새 ARN을 연결한다. 이전 ARN을 재사용하거나 Secret 값을 Terraform·출력·로그에 남기지 않는다.
4. 복원본의 Endpoint와 포트를 이전 설정과 비교한다. 서비스 계정별로 스냅샷 시점 이후의 암호 회전과 권한 변경을 대조한다. 필요한 자격 증명을 재발급하고 애플리케이션의 주소와 서비스 전용 인증 정보 주입 설정을 갱신한다. 서비스 재개 승인과 접근 권한 검토를 마친 뒤 연결 풀을 다시 연다. 관리자 암호는 서비스에 배포하지 않는다.
5. `verify-full` 연결과 데이터·Outbox 일관성을 확인한다. 백업 시점과 복원 후의 실행·마이그레이션 계정별 권한, 스키마와 Flyway 이력을 대조하고 [데이터 격리 시험](#중앙과-지역-데이터-격리)을 반복한다. Terraform 관리 대상과 복원본을 대조하고 다음 스냅샷 회차를 반영한 후 트래픽을 재개한다.
