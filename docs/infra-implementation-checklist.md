# 인프라 구현 체크리스트

[PR #8의 2차 리뷰](https://github.com/MoDuTa/infra/pull/8#pullrequestreview-6406096125), [PR #10](https://github.com/MoDuTa/infra/pull/10), [PR #12](https://github.com/MoDuTa/infra/pull/12)와 [PR #13](https://github.com/MoDuTa/infra/pull/13)의 리뷰 및 저장소 구축 전 확인 사항을 정리했다. 각 기능을 구현할 때 담당자와 최신 명세를 대조하고, 검증 결과와 PR 링크를 남긴 뒤 체크한다. 관리자와 운영진의 접속 IP 허용 목록은 도입하지 않는다.

## Kafka 구축과 시험 종료 전

[Kafka 전용 EC2](../terraform/modules/kafka/)와 로컬 모의 검사는 구현했다. 아래는 AWS 사용 승인과 백엔드 협의 후 확인할 항목이다.

- [ ] **인프라** — 환경별 승인 AMI의 소유자·리전·패치·루트 크기와 추가 디스크 부재, T3 가용성, 비용과 할당량을 대조한다. demo의 gp3 합계 30GiB, 공인 주소 없음, IMDSv2, EBS 암호화와 종료 시 삭제 설정을 확인한다.
- [ ] **일반 배포** — [루트 볼륨 검사](../terraform/modules/kafka/README.md#배포-전-루트-볼륨-검사)를 통과한 동일 저장 계획만 검토한다. 축소·삭제·교체, 외부 삭제 후 재생성, 용량 미확정 등 검사 실패 시 중단한다.
- [ ] **접근과 설치** — 사전 구성 AMI 또는 검증된 패키지, 관리·관측 및 인증서 주입 경로를 승인한다. 전용 SG에서 TLS·SASL·ACL을 시험하고 EKS 공용 SG, SSH, 컨트롤러 접근을 거부하는지 확인한다.
- [ ] **송신과 DNS** — sandbox와 demo 모두 일반 신규 송신 제한과 별개로 VPC Resolver 질의가 가능하다. 활성화 전에 [VPC DNS 정책](../terraform/modules/kafka/README.md#송신과-dns-정책), 사설 이름 해석과 실제 연결 범위를 검증한다. 필터링·질의 로그는 영향과 비용을 검토한 뒤 별도 승인받는다.
- [ ] **백엔드** — [이벤트 계약](../terraform/modules/kafka/README.md#반납과-이벤트-처리)의 명칭과 버전, 멱등 키, 토픽·파티션·소비 그룹, 재시도와 재처리 책임을 합의한다. [재고 충돌](../terraform/modules/kafka/README.md#재고-충돌-복구-시험)은 후속 대여 없는 재계산과 지자체 격리를 검증한다. [종료·요금 정정 시험](../terraform/modules/kafka/README.md#대여-종료와-요금-정정-시험)에서 역순·중복 소비와 최초 미적립 건의 지급을 대조한다.
- [ ] **성능·복구** — [장애 시험](../terraform/modules/kafka/README.md#장애와-재처리-시험)으로 단일 브로커 복구, Outbox 누적·재발행, 소비 지연과 오프셋, CPU 크레딧·힙·디스크 여유 및 보존 기간을 점검한다.
- [ ] **중지와 재기동** — [공통 종료](../README.md#공통-종료) 전제와 이벤트별 결과를 대조한다. 재사용 시 입력을 유지하고 EC2만 중지한다. 149시간의 보존 비용과 [재기동 후 브로커·오프셋](../terraform/modules/kafka/README.md#재시작과-폐기)을 확인한다.
- [ ] **최종 폐기** — 전체 시험 후 업무 대조와 복구 가능성을 확인한다. 예상한 Kafka 삭제로 인한 코드 1만 [별도 수동 심사](../terraform/modules/kafka/README.md#승인된-최종-폐기)에 부친다. 코드 2는 승인할 수 없다. 전체 계획을 검토하고 저장 계획 파일의 SHA-256, 지정 승인자의 승인 근거, 폐기 결과와 잔존 비용을 기록한다.

## 데이터 계층 구축과 복구 전

### 확정된 설계

[PR #12 추가 리뷰](https://github.com/MoDuTa/infra/pull/12#pullrequestreview-6422096102)에서 팀원이 공통 API·DB 규격과 Gateway 명세를 대조해 확인한 기준이다. 아래 체크 항목은 실제 검증이나 협의가 끝난 뒤에만 완료로 표시한다.

- [PostgreSQL](../terraform/modules/rds/README.md#계정-발급과-권한-시험-기준)은 중앙 `central_{서비스}`, 지역 `r{지자체 번호}_{서비스}`로 스키마와 실행 계정을 분리한다. 중앙은 Gateway가 검증한 소속을 애플리케이션의 `tenant_id` 조건에 적용한다. 공통 기준은 RLS 미사용이며 테이블 변경은 Flyway로 관리한다.
- [Redis 권한표](../terraform/modules/redis/README.md#용도별-접근-권한)에 따라 Account만 세션을 갱신하고 Gateway만 한도 카운터를 읽고 쓴다. Tenant만 지자체 상태를 갱신한다. 한도 집계 구간과 Redis 키의 TTL을 구분한다.

### 실제 검증과 운영 협의

- [ ] **인프라** — [환경별 입력](../terraform/README.md#데이터-계층-활성화)과 리전별 엔진·사양, 사설 서브넷과 포트별 전용 SG를 대조한다. 클러스터 공통 SG는 데이터 접근 목록에서 제외한다.
- [ ] **T3 접근 제어 검토** — `t3.large`·`t3.medium`은 Pod별 SG를 지원하지 않는다. [후속 검토안](../terraform/README.md#t3-워커를-유지하는-후속-검토안)에 따라 중앙·서울·대전 노드 그룹별 전용 SG와 접근 범위 분리, AI·플랫폼 기본 차단, 기존 클러스터 통신 보존을 서비스 소유자와 협의한다. Kubernetes NetworkPolicy, PostgreSQL 서비스별 사용자 권한과 Redis 사용자별 ACL도 함께 검증한다.
- [ ] **배포 담당자** — [전체 저장 계획 검사](../terraform/modules/rds/README.md#배포-전-필수-변경-검사)로 용량·실제 백업 시간과 유지보수 구간을 확인한다. 검사 실패 시 중단한다. 승인된 전용 SG의 실제 연결 대상과 공용 SG 차단도 확인한다.
- [ ] **DB 격리** — [권한 시험](../terraform/modules/rds/README.md#중앙과-지역-데이터-격리)으로 서울·대전 양방향 조회·변경 차단, 타 스키마 직접 조회·JOIN·수정 거부, `tenant_id` 조건 누락 검출, 중앙 관리자 범위와 연결 풀 재사용 시 격리를 확인한다. 복원 후에도 반복한다. 반납·Outbox 원자성, TLS 인증서 검증과 평문 거부도 시험한다.
- [ ] **Flyway** — 실행 계정과 마이그레이션 계정의 권한을 구분한다. 서비스별 변경 이력을 대조하고 같은 지역 서비스의 스키마 버전이 모든 지자체에서 일치하는지 확인한다. [실행 주체·동시 실행 방지·복구 및 재실행 기준](../terraform/modules/rds/README.md#추가-운영-협의), 자격 증명 주입·교체와 서비스별 연결 상한을 협의한다. Pod당 연결 5개는 초기 제안값이며 HikariCP 크기는 부하 시험 후 결정한다.
- [ ] **백엔드 문서** — Account 개별 명세의 RLS 병행 문구와 공통 규격의 불일치를 백엔드팀에서 정리한다.
- [ ] **세션 확인** — [장애별 연동 시험](../terraform/modules/redis/README.md#장애별-연동-시험)에서 키 누락·원본 확인 표시·Redis 무응답 시 요청마다 Account를 확인한다. 1초 이내 응답이 없으면 `503 GWY_SESSION_CHECK_UNAVAILABLE`로 차단하는지, 만료된 세션과 구분하는지 검증한다.
- [ ] **한도 초과와 카운터 장애** — 한도 초과 시 `429`와 `Retry-After`를 확인한다. 카운터 장애 시 로그인·인증번호 발송·비밀번호 재설정이 `503 GWY_LIMIT_UNAVAILABLE`로 거부되고 가입 동의 제시 목록 생성도 차단되는지 시험한다. 키별 TTL 수치를 협의하고 만료 동작을 검증한다.
- [ ] **대여 사전 조회** — 세션 검증을 통과한 사전 조회에서 카운터만 실패할 때 Rental로 전달하고 실제 대여 승인에는 예외를 적용하지 않는지 시험한다. `noeviction` 적용 후 메모리 부족으로 카운터 쓰기가 실패할 때도 인증·가입 동의·대여 사전 조회 각각에 같은 장애 기준을 적용하는지 확인한다.
- [ ] **인증·CI** — [Redis 사용자 그룹](../terraform/modules/redis/README.md#tls와-rbac-준비)의 기본 전권 사용자 교체, 키·명령별 ACL과 무인증 접근 거부를 확인한다. 워커 권한 확대 없이 서비스별 인증 교체와 재연결을 시험한다.
- [ ] **운영** — 백업·유지보수 시간 중복 여부, 정지·재기동, [최종 스냅샷 회차](../terraform/modules/rds/README.md#최종-스냅샷-회차)와 복원 후 관리형 암호·새 Secret ARN·Endpoint 및 서비스별 권한, Redis 초기화 전후의 세션과 한도 초과 차단을 검증한다. 시험 사이 149시간의 유지비, 관리형 Secret, 백업과 폐기 후 잔존 비용을 기록한다.

## 이미지·모델 저장소 구축과 발행 전

- [ ] **계정과 비용** — 동결·승인 후 sandbox 시드니와 demo 서울의 서비스 지원, 계정 제한, 권한·할당량과 태그를 각각 확인한다. 10GB ECR·100GB S3 Standard는 견적 기준이다. 이전 버전과 미완료 업로드, 검사·전송 비용을 확인한다.
- [ ] **백엔드팀** — [ECR 서비스 키](../terraform/modules/ecr/)와 서울·대전의 공통 이미지 범위를 확정한다. 발행할 커밋 SHA, 저장소별 불변 태그와 실제 스캔 결과를 확인하고 롤백 digest와 멀티 아키텍처 참조를 보존한다.
- [ ] **AI팀** — [모델 전용 버킷](../terraform/modules/s3/)이 상태 저장 버킷과 분리됐는지 확인한다. 모델별 경로와 버전, manifest·체크섬 형식 및 조건부 쓰기 충돌 처리를 정한다. 공개·HTTP 접근 거부와 이전 검증 버전 복원을 시험한다.
- [ ] **CI와 운영** — 이미지 발행, 모델 발행, AI 읽기 역할을 분리하고 다른 경로 접근 거부를 검증한다. ECR API·DKR, S3 및 EKS Auth 경로와 사설 DNS·보안 그룹을 확인한다. 이미지·모델 각각의 독립 롤백을 시험한다.
- [ ] **폐기** — 참조를 이전하고 백업·복원과 보존 승인을 확인한다. 이미지와 관련 아티팩트, 모델의 모든 버전·삭제 마커·미완료 업로드가 남아 있으면 강제 삭제 없이 정리를 보류한다.

## EKS 구축과 변경 전

- [ ] **환경과 승인 범위** — 로컬에서는 AWS 미접속 정적 검사와 모의 테스트만 수행한다. 동결 후 별도 승인한 sandbox는 시드니(`ap-southeast-2`) 프리티어 프로젝트의 서비스 지원·비용·최소 검증 범위를 확인한다. demo는 2027년 1월 12일 코드 동결과 사용 승인 후 교육기관 계정의 서울(`ap-northeast-2`)에서 구축한다.
- [ ] **리전별 사전 확인** — 계정, 공급자 리전, [전용 S3 버킷 위치와 상태 키](../terraform/bootstrap/README.md), 실제 사용 가능한 표준 AZ 두 개와 순서, 서비스별 권한·할당량과 애드온 빌드를 환경마다 따로 확인한다. sandbox는 NAT가 없으므로 워커 통신을 검증하기 전에 EKS를 활성화하지 않는다.
- [ ] **Service CIDR** — 기본 후보 `10.100.0.0/16`, `172.20.0.0/16`을 VPC의 모든 CIDR과 서브넷, 관리망, VPN, VPC Peering, 향후 연결망과 대조한다. 충돌 시 환경별 `eks.service_ipv4_cidr`를 처음부터 지정한다. 외부망은 자동 검사 대상이 아니다. 생성 후 변경할 수 없으며 클러스터 재생성 위험이 있다.
- [ ] **관리자 복구** — [운영 역할 교체와 동일 ARN 복구](../terraform/modules/eks/README.md#운영-역할-교체와-동일-arn-복구)에 따라 승인된 대체 역할의 사설 접근과 권한을 먼저 검증한다.
- [ ] **최초 등록 순서** — 승인된 환경에서 워커 0대일 때 `DescribeAddon`의 `status`와 `health.issues`를 기록한다. Pod Identity Agent → CNI, 병렬 kube-proxy 및 관리자 정책 연결 → 관리형 노드 그룹 → CoreDNS 순서를 확인한다. Agent가 워커 없이 `ACTIVE`가 되는지는 미확정이다. 워커를 기다린다면 반복 적용을 멈추고 CNI 자격 증명과 생성 순서를 재검토한다.
- [ ] **변경 후 확인** — [업그레이드](../terraform/modules/eks/README.md#신규-설치와-업그레이드) 시 리전별 호환 빌드와 kube-proxy 동일 마이너, DNS·서비스 통신을 검증한다. [최소·최대 수량 변경](../terraform/modules/eks/README.md#기존-그룹의-최소최대-변경) 시 실제 희망 수량을 먼저 조정한다.

## CloudFront 및 Gateway 구성 시

- [ ] **P2 · [공개 지도와 검색 응답 분리](https://github.com/MoDuTa/infra/pull/8#discussion_r4974019343)** — 공개 응답의 공유 캐시를 끄거나 캐시 키에 `X-Tenant-ID`와 결과에 영향을 주는 지도·검색 조건을 포함한다. 같은 URL에 서울과 대전 헤더를 번갈아 보내 각 지자체의 결과만 반환되는지 확인한다.
- [ ] **P2 · [로그인과 인증번호 요청 한도](https://github.com/MoDuTa/infra/pull/8#discussion_r4974019367)** — CloudFront 원본 요청 정책에 `CloudFront-Viewer-Address`를 포함하고 Gateway까지 전달되는지 확인한다. 신뢰한 경로의 사용자 IP를 기준으로 출발지 포트가 달라도 같은 한도에 합산하는지 시험한다. WAF의 과다 호출 차단 및 외부 단말 API 차단과 구분해 시험한다.

## 백엔드 연동 시

- [ ] **P2 · [청구 업무별 권한](https://github.com/MoDuTa/infra/pull/8#discussion_r4974019350)** — `/api/ops/billing`에서 중앙 MASTER의 미배정 목록 조회·배정·재배정, 청구 담당자의 본인 배정 건 처리, 타 담당자 배정 건 거절과 ROOT 단독 처리 거절을 검증한다. 운영진 IP 관련 참조는 D-GWY-07·16과 공통 규격 2장, 단말 경로는 D-GWY-15로 대조한다.
- [ ] **P3 · [지자체 상태 참고 조회](https://github.com/MoDuTa/infra/pull/8#discussion_r4974019358)** — F-TNT-13·D-TNT-14에 따라 Station 지도 조회, Policy 공개 조회·종료 통지 대조, Integration 자산 등록 결과 조회에서 지자체 상태를 참고하는지 검증한다. 키 누락·모순·조회 실패 시 Tenant에 한 번 확인하고 실패하면 확인 불가로 표시해야 한다. 대여소 재고는 Station이 관리하며 일반 지도·검색 캐시는 제외한다. Redis 누락·장애 시에도 대여·구매 판단은 각각 Rental·Billing이 보유한 사본을 따르는지 확인한다.

## Kustomize와 Argo CD 도입 시

- [ ] **P3 · [신규 배포 경로 검사](https://github.com/MoDuTa/infra/pull/8#discussion_r4974019373)** — 기존 경로는 변경 전후 렌더링 결과를 비교한다. Git에서 새로 추가된 경로는 변경 후 렌더링과 Argo CD의 `spec.source.path` 연결을 확인한다. 기존 경로 누락, 렌더링 실패, 빈 결과는 모두 검증 실패로 처리한다.
