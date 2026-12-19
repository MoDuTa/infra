# 인프라 구현 체크리스트

[PR #8의 2차 리뷰](https://github.com/MoDuTa/infra/pull/8#pullrequestreview-6406096125), [PR #10](https://github.com/MoDuTa/infra/pull/10)과 [PR #12](https://github.com/MoDuTa/infra/pull/12)의 리뷰 및 저장소 구축 전 확인 사항을 정리했다. 각 기능을 구현할 때 담당자와 최신 명세를 대조하고, 검증 결과와 PR 링크를 남긴 뒤 체크한다. 관리자와 운영진의 접속 IP 허용 목록은 도입하지 않는다.

## 데이터 계층 구축과 복구 전

- [ ] **인프라** — [환경별 입력](../terraform/README.md#데이터-계층-활성화)과 리전별 엔진·사양, 사설 서브넷과 포트별 전용 SG를 대조한다. 클러스터 공통 SG는 데이터 접근 목록에서 제외한다.
- [ ] **T3 접근 제어 검토** — `t3.large`·`t3.medium`은 Pod별 SG를 지원하지 않는다. [후속 검토안](../terraform/README.md#t3-워커를-유지하는-후속-검토안)에 따라 중앙·서울·대전 노드 그룹별 전용 SG와 접근 범위 분리, AI·플랫폼 기본 차단, 기존 클러스터 통신 보존을 서비스 소유자와 협의한다. Kubernetes NetworkPolicy, PostgreSQL 서비스별 사용자 권한과 Redis 사용자별 ACL도 함께 검증한다.
- [ ] **배포 담당자** — [전체 저장 계획 검사](../terraform/modules/rds/README.md#배포-전-필수-변경-검사)로 용량·실제 백업 시간과 유지보수 구간을 확인한다. 검사 실패 시 중단한다. 승인된 전용 SG의 실제 연결 대상과 공용 SG 차단도 확인한다.
- [ ] **백엔드·DB** — [PostgreSQL 계정과 데이터 분리](../terraform/modules/rds/README.md#인증과-데이터-분리-설계)에 따라 실행·마이그레이션 권한 분리, 타 스키마 접근 거부, 서울·대전 양방향 격리와 복원 후 권한을 검증한다. 공통 규격 5장의 RLS·마이그레이션 도구를 대조한다. 실행 주체와 연결 수를 협의하고 반납·Outbox 원자성, TLS 인증서 검증과 평문 거부를 시험한다.
- [ ] **Gateway·Account** — [Redis 권한표와 장애 시험](../terraform/modules/redis/README.md#용도별-접근-권한)에 따라 세션 원본 확인과 인증 요청 한도를 따로 시험한다. `noeviction` 적용 후 메모리 부족으로 증가가 실패하면 로그인·인증번호 요청이 차단돼야 한다. 세션 검증을 마친 대여 사전 조회의 한도 오류는 Gateway 원문과 대조한다.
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
- [ ] **P3 · [지자체 상태 참고 조회](https://github.com/MoDuTa/infra/pull/8#discussion_r4974019358)** — F-TNT-13·D-TNT-14에 따라 Tenant만 Redis에 쓰고 지도 조회에서 참고하는지 검증한다. 일반 지도·검색 캐시는 제외한다. Redis 누락·장애 시에도 대여·구매 판단은 각각 Rental·Billing이 보유한 사본을 따르는지 확인한다.

## Kustomize와 Argo CD 도입 시

- [ ] **P3 · [신규 배포 경로 검사](https://github.com/MoDuTa/infra/pull/8#discussion_r4974019373)** — 기존 경로는 변경 전후 렌더링 결과를 비교한다. Git에서 새로 추가된 경로는 변경 후 렌더링과 Argo CD의 `spec.source.path` 연결을 확인한다. 기존 경로 누락, 렌더링 실패, 빈 결과는 모두 검증 실패로 처리한다.
