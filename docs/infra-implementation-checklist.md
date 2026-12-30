# 인프라 구현 체크리스트

[PR #8의 2차 리뷰](https://github.com/MoDuTa/infra/pull/8#pullrequestreview-6406096125), [PR #10](https://github.com/MoDuTa/infra/pull/10), [PR #12](https://github.com/MoDuTa/infra/pull/12), [PR #13](https://github.com/MoDuTa/infra/pull/13), [PR #14](https://github.com/MoDuTa/infra/pull/14)의 리뷰와 [PR #15](https://github.com/MoDuTa/infra/pull/15)의 네트워크 변경 이후 구축 전 확인 사항을 정리했다. 각 기능을 구현할 때 담당자와 최신 명세를 대조하고, 검증 결과와 PR 링크를 남긴 뒤 체크한다. 관리자와 운영진의 접속 IP 허용 목록은 도입하지 않는다.

## 인프라 PR 검증

- [ ] **WBS 4.3.1.2.3** — [인프라 CI](infra-v3.md#인프라-ci)의 여섯 작업과 PR 규칙이 최신 커밋에서 성공했는지 확인한다. 실패·취소·미실행을 구분하고 실행 링크를 남긴다.
- [ ] **필수 검사 검토** — `develop`과 `main` 대상 PR에서 `Terraform / Validation`과 `Kubernetes / ALB Validation`의 실행 이력을 확인한 뒤 팀에서 필수 검사 등록을 결정한다.

## 모니터링

- [ ] [기본 구성과 선택안](monitoring-prometheus-grafana.md)의 CPU·메모리·Pod·디스크, DNS·CNI 집행과 Secret 발급 전제를 실측한다.
- [ ] WBS 4.3.2.2.1·4.3.2.2.2는 서비스별 8080 승인, 실제 대상 수와 dashboard·로그·histogram을 대조한 뒤 판정한다. 로컬 합성 시험과 구분한다.
- [ ] Kafka 지연·미발행과 장애 알림 수신은 24차에서 검증한다.

## 분산 추적

- [ ] [Zipkin 운영 절차](monitoring-zipkin.md)에 따라 WBS 4.3.2.2.2·4.3.2.2.3·5.1.5.10 중 추적 부분만 구분해 기록한다. 지표·대시보드는 아래 별도 절차를 따른다.
- [ ] 추적 설정과 별개로 [지역 승인 절차](monitoring-zipkin.md#인프라팀-승인-절차)에 따라 생성·복구 시 `moduta.io/scope=region`과 전체 Namespace 목록을 대조한다. 업무 기동 전 누락·오지정·미승인 라벨을 해소한다.
- [ ] 1/6 승인 후 추적을 끈 채 central·서울·대전에서 TCP 9411의 GET /health, HTTP 200·UP, 거부 대조와 CNI 로그, 시험 자원 회수와 워커 여유를 확인한다. 합성 전송은 별도 승인한다.
- [ ] 공통 모듈의 민감정보 제거와 Gateway 헤더 차단 구현 병합, 실제 배포 이미지 SHA·digest, 확정 변수와 환경 승인을 확인한다. 1/13 이후 실제 HTTP·Kafka·Outbox·장애 시 업무 지속과 시험별 JSON·화면·체크섬을 대조한다.

## Kafka와 Outbox 장애 대응

- [ ] [모니터링 승인 조건](monitoring-kafka-outbox.md#승인과-재현)에 따라 CNI, Kafka 읽기 권한, 관리 경로, 수신 채널과 플랫폼 여유를 대조한다.
- [ ] 승인된 시험에서 발행 대기와 소비 지연을 구분하고 복구 후 원장·재고·커밋·해제 통지를 확인한다.

## v0.45 네트워크와 시험 일정

[네트워크 모듈](../terraform/modules/network/README.md)과 [모의 연결 검사](../terraform/modules/network/tests/routes.tftest.hcl)는 로컬에서 검증한다. 팀원 개인 AWS 프리티어 계정은 사용하지 않는다. 아래 실환경 확인은 교육기관의 사용 승인을 받은 demo에서만 수행한다.

- [ ] **계정과 일정** — 2027년 1월 12일 코드 동결과 AWS 계정 사용 승인을 구분한다. 2026년 12월 29일과 2027년 1월 6일은 조기 사용 계획이다. 승인받은 날짜·시간·환경과 공백 중 유지할 자원을 [시험 일정과 비용](../README.md#비용-관리)에 대조한다.
- [ ] **변경 전** — 전체 계획에서 기존 VPC·서브넷 6개와 AZ 순서, 첫 NAT·EIP·라우팅 테이블의 교체 여부를 확인한다. EKS와 워커, 첫 워크로드 서브넷의 Kafka, RDS·Redis 서브넷 그룹에 예상 밖의 변경이 있으면 중단한다. 라우팅 전환 중 연결 단절에 대비해 기존 연결 정보와 복구 절차를 확보한다.
- [ ] **demo 송신** — 서울 두 AZ에서 각각 워크로드 기본 경로가 같은 AZ의 NAT와 서로 다른 EIP를 사용하는지 확인한다. 두 퍼블릭 서브넷은 인터넷 게이트웨이 경로를 공유한다. 데이터 서브넷에는 인터넷 기본 경로가 없어야 한다. 다른 AZ의 NAT로 자동 전환되지 않는다.
- [ ] **demo S3** — S3 게이트웨이 엔드포인트 한 개가 두 워크로드 라우팅 테이블에만 연결됐는지 확인한다. 양쪽에서 승인된 모델 읽기와 ECR 레이어 다운로드, [S3 경로 전환 후 재연결](https://docs.aws.amazon.com/vpc/latest/privatelink/vpc-endpoints-s3.html)을 시험한다. ECR 인증·매니페스트 조회와 외부 API의 NAT 경로를 따로 확인한다.
- [x] **sandbox 로컬 모의 검사** — [시드니 설정](../terraform/environments/sandbox/tests/environment.tftest.hcl)은 NAT·EIP·S3 게이트웨이 엔드포인트가 모두 0개이고 [퍼블릭 테이블에만 인터넷 기본 경로](../terraform/modules/network/tests/routes.tftest.hcl)가 있다. `workload_egress_verified`의 기본값은 `false`다. [로컬 전용 방침](../terraform/README.md#sandbox-검증-경계)에 따라 자격 증명과 S3 백엔드를 연결하지 않는다.
- [ ] **공백과 과금** — 시험 72시간과 공백 489시간을 구분해 워커 수와 [축소·복원](../terraform/modules/eks/README.md#일일-정지와-복원), Redis 유지·재생성, Kafka 볼륨 보존을 기록한다. 월 730시간을 반영한 EKS·내부 ALB·NAT 2개·공인 IPv4 2개는 실제 유지 시간과 비용을 확인한다.

## Kafka 구축과 시험 종료 전

**WBS 4.3.1.3.3 로컬 연동** — [반납 이벤트와 Outbox 시험](../scripts/kafka-outbox/README.md)을 독립적으로 두 번 실행한다. 최초 종료와 Outbox의 대여 번호·이벤트 ID·시각 및 동시 롤백을 검사한다. 대여별 잠금과 도난 전환 정정·역순 수신, 지역 불일치의 실패 토픽 전달과 같은 파티션 후속 처리를 대조한다. 정상 반납은 JSON에서 같은 `eventId`로 발행 ACK 이후 `SENT` 전환과 소비 DB 커밋 이후 오프셋 진전을 확인한다. 서울·대전 토픽을 구분하고 중복 수신에도 모의 원장 한 건과 잔액 증가 한 번만 기록되는지 대조한다. 로컬 결과로 아래 AWS 시험 항목을 완료 처리하지 않는다.

**WBS 4.3.1.3.4 로컬 소비 지연** — [소비 지연 점검표](../scripts/kafka-outbox/recovery.md#소비-지연-점검표)로 서울 파티션만 멈춘 동안의 대전 처리와 중앙 그룹 전체 중단을 구분한다. 동일 그룹으로 재가입한 뒤 여섯 파티션의 지연이 모두 0이고 예상한 대여별 원장과 잔액이 일치하는지 확인한다.

**WBS 4.3.1.3.5 로컬 브로커 복구** — [발행 재시도 대조표](../scripts/kafka-outbox/recovery.md#발행-재시도-대조표)에서 PostgreSQL에 남은 두 지역의 반납 이력과 발행 대기, 재기동 후 보존된 Kafka 데이터와 같은 ID의 재발행을 대조한다. 복구 대상 미발행·유실·중복 적립·지역 혼입과 시험 자원 잔여가 모두 0인지 확인해 실행별 결과를 보관한다.

**WBS 4.3.1.3.6·7 로컬 관리자 전환과 초기화** — [실행 절차와 인계 목록](../tests/tenant-data/README.md)에 따라 두 지역의 업무 화면과 응답, 이전 탭 및 지연 요청 처리 결과를 대조한다. 관리자와 Station 각각 세 번의 복원 후 기준값과 자원 정리 여부를 확인하고 실행별 JSON과 Markdown을 저장소 밖에 보관한다.

[Kafka 전용 EC2](../terraform/modules/kafka/)와 로컬 모의 검사는 구현했다. 아래는 AWS 사용 승인과 백엔드 협의 후 확인할 항목이다.

- [ ] **인프라** — demo의 승인 AMI의 소유자·리전·패치·루트 크기와 추가 디스크 부재, T3 가용성, 비용과 할당량을 대조한다. demo의 gp3 합계 30GiB, 공인 주소 없음, IMDSv2, EBS 암호화와 종료 시 삭제 설정을 확인한다.
- [ ] **일반 배포** — [루트 볼륨 검사](../terraform/modules/kafka/README.md#배포-전-루트-볼륨-검사)를 통과한 동일 저장 계획만 검토한다. 축소·삭제·교체, 외부 삭제 후 재생성, 용량 미확정 등 검사 실패 시 중단한다.
- [ ] **실제 수신 규칙** — 브로커 활성화 전과 SG 변경 직후마다 [전체 수신 규칙 대조](../terraform/modules/kafka/README.md#전체-수신-규칙-대조)를 실행한다. 비활성과 빈 승인을 구분하고 독립 승인표의 계정·리전·전용 SG 및 소스별 TCP 9092만 있는지 확인한다. 빈 승인에 `10.42.0.0/16` 수신이 남거나 규칙 누락·조회 실패·페이지 누락이 있으면 중단한다.
- [ ] **접근과 설치** — 사전 구성 AMI 또는 검증된 패키지, 관리·관측 및 인증서 주입 경로를 승인한다. 전용 SG에서 TLS·SASL·ACL을 시험하고 EKS 공용 SG, SSH, 컨트롤러 접근을 거부하는지 확인한다.
- [ ] **송신과 DNS** — 일반 신규 송신 제한과 별개로 VPC Resolver 질의가 가능하다. 활성화 전에 [VPC DNS 정책](../terraform/modules/kafka/README.md#송신과-dns-정책), 사설 이름 해석과 실제 연결 범위를 검증한다. 필터링·질의 로그는 영향과 비용을 검토한 뒤 별도 승인받는다.
- [ ] **백엔드** — [이벤트 계약](../terraform/modules/kafka/README.md#반납과-이벤트-처리)의 명칭과 버전, 멱등 키, 토픽·파티션·소비 그룹과 재처리 권한을 대조한다. [재고 충돌](../terraform/modules/kafka/README.md#재고-충돌-복구-시험)은 후속 대여 없는 재계산과 지자체 격리를 검증한다. [종료·요금 정정 시험](../terraform/modules/kafka/README.md#대여-종료와-요금-정정-시험)에서 역순·중복 소비와 최초 미적립 건의 지급을 대조한다.
- [ ] **성능·복구** — [장애 시험](../terraform/modules/kafka/README.md#장애와-재처리-시험)으로 단일 브로커 복구, Outbox 누적·재발행, 소비 지연과 오프셋, CPU 크레딧·힙·디스크 여유 및 보존 기간을 점검한다.
- [ ] **중지와 재기동** — [공통 종료](../README.md#공통-종료) 전제와 이벤트별 결과를 대조한다. 재사용 시 입력을 유지하고 EC2만 중지한다. 공백 중 EBS 보존 비용, 최장 183시간 후 로그 만료 여부와 [재기동 후 브로커·오프셋](../terraform/modules/kafka/README.md#재시작과-폐기)을 확인한다.
- [ ] **최종 폐기** — 전체 시험 후 업무 대조와 복구 가능성을 확인한다. 예상한 Kafka 삭제로 인한 코드 1만 [별도 수동 심사](../terraform/modules/kafka/README.md#승인된-최종-폐기)에 부친다. 코드 2는 승인할 수 없다. 전체 계획을 검토하고 저장 계획 파일의 SHA-256, 지정 승인자의 승인 근거, 폐기 결과와 잔존 비용을 기록한다.

### Kafka 토픽과 실패 처리 시험

AWS 사용 승인 후 [토픽 준비](../terraform/modules/kafka/README.md#서비스-기동과-토픽-생성), [권한 표](../terraform/modules/kafka/README.md#토픽과-컨슈머-그룹별-acl), [수신 재시도와 DLQ 운영](../terraform/modules/kafka/README.md#수신-재시도와-dlq-운영)을 대조한다. 아래 항목은 모두 실환경 시험 대기다.

- [ ] 빈 브로커에 발행 서비스를 기동해 자기 업무 토픽만 선언대로 생성되는지 확인한다.
- [ ] 같은 원본을 구독하는 두 그룹을 기동해 그룹별 재시도·DLQ가 분리되고 원본과 파티션 수가 같은지 확인한다. 수신자가 먼저 뜨면 원본 생성 없이 준비를 기다려야 한다.
- [ ] `auto.create.topics.enable=false`에서 미생성 토픽에 메타데이터를 요청해 암묵적으로 생성되지 않는지 확인한다.
- [ ] 정상 이벤트를 발행해 승인된 그룹에서 업무 결과가 한 번 반영되고 오프셋이 전진하는지 확인한다.
- [ ] Rental이 적립 대상 정상 반납 `ride-ended` 1건을 선발행한 뒤 커밋 이력이 없는 신규 Mileage 그룹을 `auto.offset.reset=earliest`로 기동한다. 준비 완료 전 [파티션별 소비 시작점](../terraform/modules/kafka/README.md#컨슈머-그룹의-소비-시작점)을 보존 범위와 대조한다. 해당 대여의 적립 원장 1건·잔액 증가 1회와 커밋 오프셋 진전을 확인한다. 같은 이벤트 중복 소비와 그룹 재기동 후 추가 적립은 0건이어야 한다.
- [ ] 기존 그룹은 강제 초기화 없이 유효한 커밋 위치에서 재개하는지 확인한다. 커밋 소실·보존 범위 이탈 시 준비를 보류하고 이미 만료된 구간은 원본·원장 대조와 별도 복구 후 중복 반영 없이 재개하는지 확인한다.
- [ ] 일시 오류를 유도해 자기 그룹의 재시도 토픽으로 전달되고 원본의 다음 이벤트 처리가 계속되는지 확인한다.
- [ ] 재시도 도중 복구해 업무 결과가 한 번만 반영되고 DLQ로 전송되지 않는지 확인한다.
- [ ] 최초 처리와 재시도 10회를 모두 실패시킨다. 1초·5초·30초·이후 5분 간격과 마지막 실패 후 해당 그룹의 DLQ 전송을 확인한다.
- [ ] 잘못된 형식과 미지원 `schemaVersion`을 각각 보내 재시도 없이 바로 DLQ로 전달되는지 확인한다.
- [ ] 정상적인 업무 거절은 처리 완료로 남고 재시도·DLQ·장애 집계가 발생하지 않는지 확인한다.
- [ ] 다른 그룹의 재시도·DLQ 쓰기와 업무 앱의 DLQ 읽기가 거부되는지 확인한다.
- [ ] 앱의 미승인 토픽 생성과 기존 토픽 삭제 요청이 모두 거부되고 기존 데이터가 유지되는지 확인한다.
- [ ] 서울·대전 간 미승인 지역 토픽 접근을 양방향으로 거부하고 계약에 따른 중앙·지역 전달은 허용하는지 확인한다.
- [ ] DLQ 적체를 유도해 인프라팀이 그룹과 오프셋을 식별하고 원문 노출 없이 경보를 받는지 확인한다.
- [ ] 승인된 도구로 재처리해 중복 적립·청구가 없고 다른 지자체와 그룹의 업무 결과가 그대로인지 대조한다.
- [ ] 데이터가 있는 토픽을 두고 서비스를 재기동해 토픽 ID·설정·기존 레코드를 대조한다. 선언과 다르면 자동 변경 없이 준비가 보류되는지 확인한다.
- [ ] 두 Pod가 동시에 같은 토픽을 요청해 토픽이 하나만 생성되고 두 Pod 모두 설정과 리더를 확인한 뒤 준비되는지 확인한다.

## 노드 그룹별 데이터 접근

- [x] **코드와 로컬 검증** — [정책](../terraform/modules/node-access/)과 [EKS 연결](../terraform/modules/eks/node-groups.tf)을 구현했다. [sandbox](../terraform/environments/sandbox/tests/node-access.tftest.hcl)의 미확정 SG ID와 [demo](../terraform/environments/demo/tests/node-access.tftest.hcl)의 추가·회수·분리를 모의 검증했다. 기본값은 두 환경 모두 `node_data_access = {}`다.
- [ ] **팀 협의** — 역할과 서비스별 담당자·목적지·포트·승인 기간을 기록한다. 중앙·서울·대전만 검토하고 AI·플랫폼은 제외한다. 수동 SG의 소유자와 실제 송신 인터페이스를 대조한다.
- [ ] **AWS 승인 후** — [단계별 변경과 복구](../terraform/modules/node-access/README.md#승인-후-추가회수와-복구)에 따라 워커 교체 영향, 공용 SG 유지, 등록·DNS·제어 영역 통신, 허용·거부·회수, 기존 세션과 ENI 분리를 확인한다. 동일 노드의 Pod 격리, NetworkPolicy 집행, PostgreSQL 권한·Redis ACL·Kafka ACL과 서비스 인증을 함께 시험한다.

## 데이터 계층 구축과 복구 전

### 확정된 설계

[PR #12 추가 리뷰](https://github.com/MoDuTa/infra/pull/12#pullrequestreview-6422096102)에서 팀원이 공통 API·DB 규격과 Gateway 명세를 대조해 확인한 기준이다. 아래 체크 항목은 실제 검증이나 협의가 끝난 뒤에만 완료로 표시한다.

- [PostgreSQL](../terraform/modules/rds/README.md#계정-발급과-권한-시험-기준)은 중앙 `central_{서비스}`, 지역 `r{지자체 번호}_{서비스}`로 스키마와 실행 계정을 분리한다. 중앙은 Gateway가 검증한 소속을 애플리케이션의 `tenant_id` 조건에 적용한다. 공통 기준은 RLS 미사용이며 테이블 변경은 Flyway로 관리한다.
- [Redis 권한표](../terraform/modules/redis/README.md#용도별-접근-권한)에 따라 Account만 세션을 갱신하고 Gateway만 한도 카운터를 읽고 쓴다. Tenant만 지자체 상태를 갱신한다. 한도 집계 구간과 Redis 키의 TTL을 구분한다.

### 실제 검증과 운영 협의

- [ ] **인프라** — [환경별 입력](../terraform/README.md#데이터-계층-활성화)과 리전별 엔진·사양, 사설 서브넷과 포트별 전용 SG를 대조한다. 클러스터 공통 SG는 데이터 접근 목록에서 제외한다.
- [ ] **배포 담당자** — [전체 저장 계획 검사](../terraform/modules/rds/README.md#배포-전-필수-변경-검사)로 용량·실제 백업 시간과 유지보수 구간을 확인한다. 검사 실패 시 일반 배포를 중단한다. 승인된 전용 SG의 실제 연결 대상과 공용 SG 차단도 확인한다.
- [ ] **DB 격리** — [권한 시험](../terraform/modules/rds/README.md#중앙과-지역-데이터-격리)으로 서울·대전 양방향 조회·변경 차단, 타 스키마 직접 조회·JOIN·수정 거부, `tenant_id` 조건 누락 검출, 중앙 관리자 범위와 연결 풀 재사용 시 격리를 확인한다. 복원 후에도 반복한다. 반납·Outbox 원자성, TLS 인증서 검증과 평문 거부도 시험한다.
- [ ] **Flyway** — 실행 계정과 마이그레이션 계정의 권한을 구분한다. 서비스별 변경 이력을 대조하고 같은 지역 서비스의 스키마 버전이 모든 지자체에서 일치하는지 확인한다. [실행 주체·동시 실행 방지·복구 및 재실행 기준](../terraform/modules/rds/README.md#추가-운영-협의), 자격 증명 주입·교체와 서비스별 연결 상한을 협의한다. Pod당 연결 5개는 초기 제안값이며 HikariCP 크기는 부하 시험 후 결정한다.
- [ ] **백엔드 문서** — Account 개별 명세의 RLS 병행 문구와 공통 규격의 불일치를 백엔드팀에서 정리한다.
- [ ] **세션 확인** — [장애별 연동 시험](../terraform/modules/redis/README.md#장애별-연동-시험)에서 키 누락·원본 확인 표시·Redis 무응답 시 요청마다 Account를 확인한다. 1초 이내 응답이 없으면 `503 GWY_SESSION_CHECK_UNAVAILABLE`로 차단하는지, 만료된 세션과 구분하는지 검증한다.
- [ ] **한도 초과와 카운터 장애** — 한도 초과 시 `429`와 `Retry-After`를 확인한다. 카운터 장애 시 로그인·인증번호 발송·비밀번호 재설정이 `503 GWY_LIMIT_UNAVAILABLE`로 거부되고 가입 동의 제시 목록 생성도 차단되는지 시험한다. 키별 TTL 수치를 협의하고 만료 동작을 검증한다.
- [ ] **대여 사전 조회** — 세션 검증을 통과한 사전 조회에서 카운터만 실패할 때 Rental로 전달하고 실제 대여 승인에는 예외를 적용하지 않는지 시험한다. `noeviction` 적용 후 메모리 부족으로 카운터 쓰기가 실패할 때도 인증·가입 동의·대여 사전 조회 각각에 같은 장애 기준을 적용하는지 확인한다.
- [ ] **인증·CI** — [Redis 사용자 그룹](../terraform/modules/redis/README.md#tls와-rbac-준비)의 기본 전권 사용자 교체, 키·명령별 ACL과 무인증 접근 거부를 확인한다. 워커 권한 확대 없이 서비스별 인증 교체와 재연결을 시험한다.
- [ ] **[RDS 최종 폐기](../terraform/modules/rds/README.md#최종-폐기와-복구)** — 삭제 보호를 유지한 채 모든 역할의 RDS 접근만 회수하고 신규 연결 차단, 수동 SG와 Redis·Kafka 접근 유지를 확인한다. 보호 해제와 삭제를 별도 심사하고 중단 시 DB 상태에 따른 보호 복구 또는 스냅샷 복원을 검증한다.
- [ ] **운영** — 백업·유지보수 시간 중복 여부, 정지·재기동, [최종 스냅샷 회차](../terraform/modules/rds/README.md#최종-스냅샷-회차)와 복원 후 관리형 암호·새 Secret ARN·Endpoint 및 서비스별 권한, Redis 초기화 전후의 세션과 한도 초과 차단을 검증한다. RDS 견적의 gp2와 구현의 gp3 차이를 확인한다. [첫 공백 183시간 중 RDS 자동 재시작](../terraform/modules/rds/README.md#일일-정지와-복원)에 대비해 담당자와 추가 비용 승인 범위를 확인한다. 관리형 Secret, 백업과 폐기 후 잔존 비용을 기록한다.

## 이미지·모델 저장소 구축과 발행 전

- [x] **로컬 검사** — [발행 모듈](../terraform/modules/github-oidc-ecr/)과 demo에서 기본 비활성, 공급자 생성·재사용, 저장소별 main 신뢰와 발행 정책, 승인표 주입·교차 배정 거부, 부분 요청과 단계별 회수를 모의 검증했다. [실제 승인표 검사](../terraform/environments/demo/tests/github-ecr-inventory.tftest.hcl)에서 backend 중앙 12종·지역 7종과 admin-web 단일 키, 중복·교집합 없음, 두 역할의 정책별 ARN과 양방향 회수를 확인했다.
- [ ] **권한 승인** — 계정에 등록된 공급자와 관리 주체를 확인한다. GitHub 저장소별 ID·subject 설정과 main 보호를 다시 확인하고 서비스·인프라 담당자가 [승인표](../terraform/environments/demo/github-ecr-approvals/outputs.tf)를 발행 요청과 별도로 검토한다. 중앙과 지역 Rental을 구분하고 서울·대전이 지역 이미지를 공유하는지 대조한다. `prediction`은 backend에만 두고 AI 추론 역할은 제외한다. 서비스별 `ci/ecr-approval.json`과 실제 발행 요청, 역할 ARN, ECR 태그 불변 설정을 대조한 후 별도로 발행 활성화를 승인한다.
- [ ] **실환경 확인** — [STS와 ECR 허용·거부 시험](../terraform/modules/github-oidc-ecr/README.md#승인-후-시험)을 수행한다. [회수 절차](../terraform/modules/github-oidc-ecr/README.md#권한-회수)에 따라 대상 요청을 축소하고 접근 거부를 확인한 후 승인표를 갱신한다. 다른 역할·공유 공급자·ECR이 유지되는지 확인한다.
- [ ] **계정과 비용** — 사용 승인 후 서울 리전 demo의 서비스 지원, 계정 제한, 권한·할당량과 태그를 확인한다. 10GB ECR·100GB S3 Standard는 견적 기준이다. 이전 버전과 미완료 업로드, 검사·전송 비용을 확인한다.
- [ ] **백엔드팀** — [ECR 서비스 키](../terraform/modules/ecr/)와 서울·대전의 공통 이미지 범위를 확정한다. 발행할 커밋 SHA, 저장소별 불변 태그와 실제 스캔 결과를 확인하고 롤백 digest와 멀티 아키텍처 참조를 보존한다.
- [ ] **AI팀** — [모델 전용 버킷](../terraform/modules/s3/)이 상태 저장 버킷과 분리됐는지 확인한다. 모델별 경로와 버전, manifest·체크섬 형식 및 조건부 쓰기 충돌 처리를 정한다. 공개·HTTP 접근 거부와 이전 검증 버전 복원을 시험한다.
- [ ] **CI와 운영** — 이미지 발행, 모델 발행, AI 읽기 역할을 분리하고 다른 경로 접근 거부를 검증한다. ECR API·DKR, S3 및 EKS Auth 경로와 사설 DNS·보안 그룹을 확인한다. 이미지·모델 각각의 독립 롤백을 시험한다.
- [ ] **폐기** — 참조를 이전하고 백업·복원과 보존 승인을 확인한다. 이미지와 관련 아티팩트, 모델의 모든 버전·삭제 마커·미완료 업로드가 남아 있으면 강제 삭제 없이 정리를 보류한다.

## EKS 구축과 변경 전

- [ ] **환경과 승인 범위** — demo의 승인된 기간과 범위를 확인하고 교육기관 계정의 서울(`ap-northeast-2`)에서 구축한다.
- [ ] **demo 사전 확인** — 계정, 공급자 리전, [전용 S3 버킷 위치와 상태 키](../terraform/bootstrap/README.md), 실제 사용 가능한 표준 AZ 두 개와 순서, 서비스별 권한·할당량과 애드온 빌드를 확인한다. 두 워크로드 서브넷의 송신 경로를 각각 검증한다.
- [ ] **Service CIDR** — 기본 후보 `10.100.0.0/16`, `172.20.0.0/16`을 VPC의 모든 CIDR과 서브넷, 관리망, VPN, VPC Peering, 향후 연결망과 대조한다. 충돌 시 환경별 `eks.service_ipv4_cidr`를 처음부터 지정한다. 외부망은 자동 검사 대상이 아니다. 생성 후 변경할 수 없으며 클러스터 재생성 위험이 있다.
- [ ] **관리자 복구** — [운영 역할 교체와 동일 ARN 복구](../terraform/modules/eks/README.md#운영-역할-교체와-동일-arn-복구)에 따라 승인된 대체 역할의 사설 접근과 권한을 먼저 검증한다.
- [ ] **최초 등록 순서** — 승인된 환경에서 워커 0대일 때 `DescribeAddon`의 `status`와 `health.issues`를 기록한다. Pod Identity Agent → CNI, 병렬 kube-proxy 및 관리자 정책 연결 → 관리형 노드 그룹 → CoreDNS 순서를 확인한다. Agent가 워커 없이 `ACTIVE`가 되는지는 미확정이다. 워커를 기다린다면 반복 적용을 멈추고 CNI 자격 증명과 생성 순서를 재검토한다.
- [ ] **변경 후 확인** — [업그레이드](../terraform/modules/eks/README.md#신규-설치와-업그레이드) 시 리전별 호환 빌드와 kube-proxy 동일 마이너, DNS·서비스 통신을 검증한다. [최소·최대 수량 변경](../terraform/modules/eks/README.md#기존-그룹의-최소최대-변경) 시 실제 희망 수량을 먼저 조정한다.

## 공유 내부 ALB와 Controller

- [x] **로컬 검증 범위** — [Controller 전용 IAM·Pod Identity와 SG](../terraform/modules/alb-controller/README.md), 중앙 워커의 대상 SG, [Controller 설정](../kubernetes/controller/README.md)과 [두 Ingress](../kubernetes/ingress/README.md)를 모의 시험과 로컬 렌더링으로 검사한다. 기본값은 `alb_controller = null`이다.
- [ ] **연동 계약** — Gateway와 웹 담당자가 이름·네임스페이스·포트·선택자·준비 경로를 확인한다. 특히 관리자 웹의 `central/admin-web:80` → 3000은 제안이다. 각 Service는 애플리케이션 배포에서 한 번만 관리하고 검증용 리소스를 배포하지 않는다.
- [ ] **설치 전** — 교육기관 demo에서 유효한 전용 IAM 정책·역할과 Pod Identity 연결을 확인한다. `aws-node`의 기존 CNI 역할을 유지하고 Controller 권한이 워커에 없음을 점검한다. 승인된 VPC와 두 AZ의 워크로드 서브넷·전용 SG를 대조하고 중앙 워커 교체 여부와 일시적 용량을 검토한다.
- [ ] **설치 후** — 플랫폼 워커에서 Controller와 Pod Identity Agent를 확인하고 cert-manager, 웹훅 인증서·신뢰 체인·만료와 제어 영역 연결을 검증한다. 기존 사설 API와 노드 통신, IMDSv2 제한, 데이터 접근 규칙의 유지 여부도 확인한다.
- [ ] **Ingress 웹훅 장애 격리** — [격리 시험 절차](../kubernetes/controller/README.md#장애와-제거)에 따라 정상·장애·복구 시 생성과 수정을 대조한다. 장애 중 `central`의 요청 거부와 다른 네임스페이스의 `vingress` 미호출을 확인하고 기존 ALB 트래픽을 별도로 기록한다.
- [ ] **접근 경계** — ALB가 내부용 한 개이고 승인된 전용 SG만 사용하며 수신은 닫혀 있는지 확인한다. 중앙 워커 대상 SG에 TCP 8080·3000으로만 연결하고 공개 CIDR 허용과 중복 규칙 관리를 금지한다. 다른 배포 주체의 IngressGroup 참여와 우선순위 변경을 방지하는 권한 설정을 검증한다.
- [ ] **경로와 복구** — [대상 등록 절차](../kubernetes/ingress/README.md)에 따라 실제 Service·Ingress·대상 그룹 연결을 먼저 확인하고 Pod를 시작한다. 승인된 경로가 준비되면 `/api`와 하위 요청만 Gateway에 도달하고 `/apiary`·`/apix`는 웹으로 가는지 시험한다. 대상별 HTTP 200과 교체 중 등록·해제, 단일 Pod 장애, Controller 재기동 후 기존 ALB 유지 여부를 확인한다. 마지막 Ingress 삭제 전 연결된 원본을 분리하고 Controller가 finalizer와 AWS 자원을 정리한 뒤에만 전용 권한과 SG를 회수한다.

## CloudFront 및 Gateway 구성 시

- [ ] **후속 연결** — ALB와 VPC Origin의 식별자·승인 출발지를 확인한 뒤 전용 SG의 리스너 수신을 제한적으로 열고 임시 허용을 회수한다. `Authorization`·`X-Tenant-ID` 전달과 Gateway의 단일 `/api` 제거를 확인한다. 외부 `/api/device/*` 차단은 WAF 구현 후 시험한다.

- [ ] **P2 · [공개 지도와 검색 응답 분리](https://github.com/MoDuTa/infra/pull/8#discussion_r4974019343)** — 공개 응답의 공유 캐시를 끄거나 캐시 키에 `X-Tenant-ID`와 결과에 영향을 주는 지도·검색 조건을 포함한다. 같은 URL에 서울과 대전 헤더를 번갈아 보내 각 지자체의 결과만 반환되는지 확인한다.
- [ ] **P2 · [로그인과 인증번호 요청 한도](https://github.com/MoDuTa/infra/pull/8#discussion_r4974019367)** — CloudFront 원본 요청 정책에 `CloudFront-Viewer-Address`를 포함하고 Gateway까지 전달되는지 확인한다. 신뢰한 경로의 사용자 IP를 기준으로 출발지 포트가 달라도 같은 한도에 합산하는지 시험한다. WAF의 과다 호출 차단 및 외부 단말 API 차단과 구분해 시험한다.

## 백엔드 연동 시

- [ ] **P2 · [청구 업무별 권한](https://github.com/MoDuTa/infra/pull/8#discussion_r4974019350)** — `/api/ops/billing`에서 중앙 MASTER의 미배정 목록 조회·배정·재배정, 청구 담당자의 본인 배정 건 처리, 타 담당자 배정 건 거절과 ROOT 단독 처리 거절을 검증한다. 운영진 IP 관련 참조는 D-GWY-07·16과 공통 규격 2장, 단말 경로는 D-GWY-15로 대조한다.
- [ ] **P3 · [지자체 상태 참고 조회](https://github.com/MoDuTa/infra/pull/8#discussion_r4974019358)** — F-TNT-13·D-TNT-14에 따라 Station 지도 조회, Policy 공개 조회·종료 통지 대조, Integration 자산 등록 결과 조회에서 지자체 상태를 참고하는지 검증한다. 키 누락·모순·조회 실패 시 Tenant에 한 번 확인하고 실패하면 확인 불가로 표시해야 한다. 대여소 재고는 Station이 관리하며 일반 지도·검색 캐시는 제외한다. Redis 누락·장애 시에도 대여·구매 판단은 각각 Rental·Billing이 보유한 사본을 따르는지 확인한다.

## Kustomize와 Argo CD 연동 시

- [x] **P3 · [신규 배포 경로 검사](https://github.com/MoDuTa/infra/pull/8#discussion_r4974019373)** — 기존 경로는 변경 전후 렌더링 결과를 비교한다. Git에서 새로 추가된 경로는 변경 후 렌더링과 Argo CD의 `spec.source.path` 연결을 확인한다. 기존 경로 누락, 렌더링 실패, 빈 결과는 모두 검증 실패로 처리한다.

- [x] [GitOps 로컬 검사](../argocd/README.md)로 27개 Service와 비활성 등록, 합성 승격·장애·최종 정상 버전 복구, 중단·철거 후 지연 작업 차단을 확인한다.
- [x] **지역별 설정 모의 검증** — [Gateway 계약](gateway-regions.md)을 기준으로 ConfigMap 해시·두 Pod 순차 교체·원복·철거 번호 보존과 다섯 가지 합성 증빙을 대조한다. 기간 경과 유형은 [로컬 모의 검증](tenant-checks.md#철거-유형과-중앙-rental의-독립-검증)으로 한정한다.
- [ ] **실제 연동** — 외부 파일 로딩, 서로 다른 Gateway UID, 새 증빙과 기존 증빙 무효화, Tenant의 현재 회원 상태 조회와 삭제 직전 승인 재조회, 결과 전달 실패 시 보류를 실측한다. 서울 철거 시험은 로컬 격리 환경에서만 진행한다.
- [ ] **플랫폼·보안** — 교육기관 demo 승인, main 기준 트리, 보호 규칙·신뢰할 증빙 발급자·병합까지 유지하는 직렬화, Argo CD 설치와 최소 권한을 확인한다. 코드 및 합성 증빙만으로 배포를 개시하지 않는다.
- [ ] **백엔드·웹** — 실제 지자체 번호·Gateway 설정, 두 Gateway의 권한·경로, ALB 등록, 앱과 Flyway의 별도 계정·Secret, DB 연결 상한, 과거 이미지의 새 스키마 호환성을 확인한다.
- [ ] **운영** — 실패·시간 초과·재시도·증빙 보존과 복구 후 새 Pod의 버전·응답을 실측한다. 철거·중단·일일 종료 후 재생성 차단을 검증한다.
- [ ] **AI** — 이미지와 모델별 실제 준비 상태, 모델 버전 보고와 응답 계약, 이전 버전의 보존·복원을 승인받고 별도 시험한다.
