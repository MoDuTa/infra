# 업무 데이터용 RDS PostgreSQL

[환경별 설정](../../README.md#데이터-계층-활성화) · [모의 테스트](tests/rds.tftest.hcl) · [시험일별 종료와 복원](../../../README.md#시험일별-종료와-복원)

## 구현한 구성

활성화한 환경에서 중앙·서울·대전이 PostgreSQL 인스턴스 **한 대**를 공유한다. demo 신청 사양은 `db.t4g.medium`, Single-AZ, 50GB, 51시간에 11.75 USD다. 스토리지 종류가 명시되지 않아 [gp3](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/CHAP_Storage.html) 50GiB를 제안값으로 구현했다. 자동 용량 확장과 유료 추가 모니터링은 껐다. Read Replica, RDS Proxy, 별도 KMS 키는 만들지 않는다.

| 모듈 입력 | 기준 |
| --- | --- |
| `environment`, `vpc_id`, `data_subnet_ids` | 환경 루트가 이름, VPC 및 서로 다른 AZ의 데이터 서브넷 두 개를 전달한다. |
| `client_security_group_ids` | 애플리케이션 이름과 승인된 SG ID의 맵. 기본 `{}`이며 지정한 SG에서만 TCP 5432를 허용한다. |
| `engine_version` | 필수 메이저 문자열 `"16"` 또는 `"17"`. 16은 호환성 확인을 위한 제안이다. |
| `instance_class`, `allocated_storage` | demo는 신청값으로 제한한다. sandbox는 별도 승인 후 `db.t3.micro` 또는 `db.t4g.micro/small/medium` 중 한 유형과 20~50GiB 정수 용량을 입력한다. |
| `backup_retention_period` | 자동 백업 1~35일. 기본 7일은 시험용 제안이다. |
| `maintenance_window` | 선택 입력. UTC 기준 `sun:17:00-sun:18:00`처럼 최소 30분을 지정한다. 생략하면 RDS가 선택한다. 자동 백업 시간과 시험 일정에 겹치지 않는지 확인한다. |
| `deletion_protection` | 기본 `true`. 승인받은 최종 폐기 준비 단계에서만 해제한다. |

환경 출력 `rds`에는 `identifier`(예시 `moduta-demo-postgres`), `arn`, `address`, `port`, `db_name`, `security_group_id`, `db_subnet_group_name`과 `client_security_group_ids`만 있다. 두 서브넷은 배치 후보이며 동기 복제나 자동 장애 전환을 제공하지 않는다. 공인 접근을 끄고 전용 SG를 사용한다.

## 버전과 TLS

- [RDS 지원 일정](https://docs.aws.amazon.com/AmazonRDS/latest/PostgreSQLReleaseNotes/postgresql-release-calendar.html)상 16과 17은 2027년 1월에 표준 지원 대상이다. [클래스별 지원표](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/Concepts.DBInstanceClass.Support.html)와 실제 리전별 제공 버전, JDBC 드라이버, 확장 및 마이그레이션 도구 호환성을 승인 후 대조한다. 메이저만 요청하므로 실제 선택된 마이너 버전을 기록한다.
- 자동 마이너 업그레이드는 허용하고 메이저 변경은 차단한다. [Extended Support 가입](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/extended-support-creating-db-instance.html)을 끈다. 표준 지원 종료 후 생성 거절이나 강제 업그레이드 위험이 있으므로 종료 전에 복원본으로 업그레이드를 검증한다.
- 엔진 값으로 `postgres16` 또는 `postgres17` 패밀리를 파생한다. 전용 파라미터 그룹에서 [rds.force_ssl](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/PostgreSQL.Concepts.General.SSL.html)을 1로 설정한다. 변경은 재기동 대기 방식이다. 적용 상태와 재기동 필요 여부를 확인한 뒤 평문 연결 거부를 시험한다.
- 클라이언트는 최신 RDS CA 번들을 신뢰 저장소에 배포하고 `sslmode=verify-full`로 인증서 체인과 `address`의 원본 DNS 이름을 모두 검증한다. 잘못된 CA와 다른 호스트 이름으로 연결 실패를 확인하고 인증서 교체 전에 새 번들을 배포한다.

## 인증과 데이터 분리 설계

초기 DB 이름은 `moduta`, 복구·초기 설정용 관리자는 `modutaadmin`이다. [RDS 관리형 암호](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/rds-secrets-manager.html)를 사용한다. Terraform은 암호나 Secret 값을 입력·조회·출력하지 않는다. 상태에는 리소스와 Secret 메타데이터가 남을 수 있으므로 기존 암호화와 접근 제한을 유지한다. 구축 역할의 `kms:DescribeKey`, `secretsmanager:CreateSecret`, `secretsmanager:TagResource` 등 필수 권한을 확인한다. Secret 보관과 API 사용 비용을 별도로 산정한다.

애플리케이션은 관리자를 공유하지 않는다. 다음 사항은 백엔드팀과 확정한다. 이 모듈은 SQL, 스키마, 테이블, 서비스 사용자나 마이그레이션을 실행하지 않는다.

1. Account, Tenant, Rental, Station, Bike, Billing, Payment, Mileage, Field-ops, Report의 소유 경계를 검토한다. 서비스별 스키마와 전용 사용자, 실행·마이그레이션 권한 분리, 자격 증명 주입과 교체 방식을 결정한다. 워커 IAM에 Secret 읽기 권한을 추가하지 않는다.
2. 중앙 운영자의 교차 지자체 조회 범위와 지자체 관리자의 소속 범위를 정의한다. 전용 역할·스키마 또는 행 수준 보안 등 후보를 비교한다. 서울 자격으로 대전 데이터를 읽거나 변경할 수 없는지, 중앙 계정도 승인 범위만 조회하는지 시험한다.
3. HikariCP의 최대 연결 수를 **서비스별 최대 동시 Pod 수 × Pod당 각 풀의 maximumPoolSize 합계**로 산정한 뒤 전체 서비스를 합산한다. HPA 상한, 롤링 업데이트 중 겹치는 Pod, Outbox 발행기, 배치·마이그레이션과 운영 여유를 포함한다. RDS 예약 연결을 제외한 실제 `max_connections` 안에서 대기 시간과 타임아웃을 부하 시험한다.
4. 서비스 소유자가 Flyway 또는 Liquibase 적용 주체와 버전 충돌 방지·실패 복구 절차를 확정한다. **반납 이력과 Outbox 이벤트는 같은 PostgreSQL 트랜잭션에 저장**한다. 커밋 후 발행하고 Kafka 장애 시 재시도한다. 중복 이벤트 소비로 마일리지가 중복 적립되지 않아야 한다.

## 일일 정지와 복원

**`rds = null`이나 입력 제거는 삭제 계획을 만든다. 일일 정지에는 기존 Terraform 구성을 그대로 둔다.**

시험 종료 시 새 요청·예약 작업을 막고 트랜잭션, 미발행 Outbox와 소비 결과를 대조한다. 업무 Pod와 연결 풀을 내린 뒤 운영자 승인을 받아 [RDS 임시 정지](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_StopInstance.html)를 수행하고 정지 시각과 상태를 기록한다. 정지 중에도 스토리지·백업·스냅샷 비용이 남고 연속 7일 후 자동 기동된다. 다음 시험 전 승인된 기동 후 가용 상태, TLS, 백업 시점, Outbox와 연결 풀을 확인하고 트래픽을 재개한다.

## 최종 폐기와 복구

1. 서비스 쓰기와 예약 작업을 중단한다.
2. DB 연결·진행 중 트랜잭션·미처리 이벤트를 대조한다. 누락이 있으면 폐기를 보류한다.
3. 백업 보존 기간과 최근 복구 시점을 확인한다. 격리된 복원본에서 업무 데이터와 Outbox의 일관성을 검증한다.
4. 삭제 승인을 받고 기존 입력을 유지한 채 `deletion_protection = false`만 별도 검토·반영한다. 실제 해제 여부를 확인한다.
5. `skip_final_snapshot = false`를 유지한다. 최종 이름은 `moduta-<환경>-postgres-final-<terraform_data ID>`다. ID는 계획 간 고정되며 모듈을 완전히 폐기하고 다시 만들면 바뀐다. DB 단독 교체·복원 시에는 재사용될 수 있다. 이름 충돌 시 삭제를 멈추고 내장 리소스의 새 ID와 최종 이름을 별도 변경으로 먼저 상태에 반영한다.
6. 이후에만 입력 제거에 따른 별도 삭제 계획을 검토한다. 다른 자원 변경이 섞이면 중단한다. 승인 후 [삭제 및 최종 스냅샷](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_DeleteInstance.html) 완료를 확인한다.
7. [Provider 6.25.0](https://github.com/hashicorp/terraform-provider-aws/blob/v6.25.0/website/docs/r/db_instance.html.markdown)의 기본값에 따라 삭제 시 자동 백업은 제거된다. 최종·수동 스냅샷과 별도 보존 백업의 소유자, 만료일, 잔존 비용을 확인한다.

[스냅샷 복원](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_RestoreFromSnapshot.html)은 새 인스턴스를 만든다. 원본 삭제 시 관리형 Secret도 삭제되므로 복원본의 관리자 인증과 서비스별 주입 경로를 확인한다. 사설 서브넷, SG, 파라미터 그룹과 삭제 보호를 다시 확인하고 Terraform 관리 대상과 실제 인스턴스를 일치시킨 뒤 새 주소로 전환한다.
