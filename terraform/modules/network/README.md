# 두 가용 영역의 네트워크

[환경별 입력](../../README.md#환경별-네트워크와-활성화) · [CIDR 계산](layout/main.tf) · [경로 구성](routes.tf) · [모의 시험](tests/routes.tftest.hcl) · [운영 체크리스트](../../../docs/infra-implementation-checklist.md#v045-네트워크와-시험-일정)

v0.45에서도 환경마다 VPC 1개와 서브넷 6개를 구성한다. `availability_zones`에 입력한 두 AZ의 순서가 서브넷·NAT의 인덱스다. demo 사용 승인 후 실제 AZ와 순서를 확인하고 기존 환경에서는 재정렬하지 않는다.

| 환경 | `enable_nat` | NAT / EIP | 명시적 라우팅 테이블 | S3 Gateway Endpoint |
| --- | --- | --- | --- | --- |
| sandbox · 시드니 | `false` | 0 / 0 | public, workload, data | 없음 |
| demo · 서울 | `true` | 2 / 2 | public, workload, workload-1, data | 워크로드 두 테이블이 1개 공유 |

위 두 조합만 허용한다. sandbox는 로컬 정적·모의 검증 전용이다. `workload_egress_verified`의 기본값은 `false`이며 EKS 모의 시험에서만 송신 경로가 검증된 조건을 가정한다. 실제 AWS 구축은 교육기관의 사용 승인을 받은 demo로 한정한다.

## 내부 ALB 배치

두 AZ의 `workload-0`과 `workload-1`에만 `kubernetes.io/role/internal-elb = 1` 검색 태그를 유지한다. [demo의 Controller 설정](../alb-controller/README.md)에 전달하는 `workload_subnet_ids`를 기존 VPC·AZ 순서와 대조한다. [두 Ingress](../../../kubernetes/ingress/README.md)에 같은 두 서브넷과 수신을 닫은 전용 SG를 명시한다. public·data 서브넷이나 기본 SG로 대체하지 않는다. ALB·리스너·대상 그룹은 Controller가 관리한다.

## 기본 경로와 S3

두 환경의 `public-0`과 `public-1`은 인터넷 게이트웨이(IGW)로 향하는 기본 경로를 공유한다. `data-0`과 `data-1`은 인터넷 기본 경로와 S3 엔드포인트 연결이 없는 테이블을 공유한다. sandbox의 워크로드에도 인터넷 기본 경로가 없다.

| demo 출발지 | 테이블 키 | IPv4 기본 경로 | 같은 리전의 S3 |
| --- | --- | --- | --- |
| `workload-0` | `workload` | `public-0`의 NAT 0과 EIP 0 → IGW | 공유 Gateway Endpoint |
| `workload-1` | `workload-1` | `public-1`의 NAT 1과 EIP 1 → IGW | 공유 Gateway Endpoint |

- [같은 AZ의 NAT](https://docs.aws.amazon.com/vpc/latest/userguide/nat-gateway-basics.html)로 송신한다. 한 AZ의 NAT 장애 시 다른 AZ로 기본 경로가 자동 전환되지 않는다. 외부 시스템이 출발지 IP를 제한하면 두 EIP를 모두 검토한다.
- `aws_vpc_endpoint.s3[0]`의 `route_table_ids`에만 두 워크로드 테이블을 지정한다. AWS가 추가하는 [서울 S3 접두사 목록 경로](https://docs.aws.amazon.com/vpc/latest/privatelink/gateway-endpoints.html)가 인터넷 기본 경로보다 우선한다. 별도 연결 리소스나 S3 정적 경로를 만들지 않는다.
- 서울 S3의 AI 모델과 [ECR 이미지 레이어](https://docs.aws.amazon.com/AmazonECR/latest/userguide/vpc-endpoints.html) 다운로드는 NAT를 거치지 않는다. ECR 인증·API·매니페스트, GitHub와 Argo CD의 Git 조회, 외부 API는 NAT를 사용한다. 유료 인터페이스 엔드포인트는 구성하지 않는다. [Kafka의 신규 송신 제한](../kafka/security.tf)은 그대로다.

## 엔드포인트 정책

모델 버킷은 기본 비활성이고 워커가 필요한 S3 대상 전체는 아직 확정되지 않았다. 네트워크는 버킷 출력을 참조하지 않고 `com.amazonaws.ap-northeast-2.s3`에 [AWS 기본 엔드포인트 정책](https://docs.aws.amazon.com/vpc/latest/privatelink/vpc-endpoints-access.html)을 사용한다. 이 정책은 엔드포인트 자체에서 S3 대상을 제한하지 않는다. 호출 주체와 버킷의 기존 권한 평가가 계속 적용되며 새 IAM 또는 SG 허용 규칙을 추가하지 않는다.

향후 제한할 때는 승인된 모델 경로와 작업, 시스템이 사용하는 버킷을 조사하고 서울 ECR 레이어 버킷 `arn:aws:s3:::prod-ap-northeast-2-starport-layer-bucket/*`의 `s3:GetObject`도 포함한다. 모델만 허용하면 이미지 가져오기가 실패할 수 있다. [모델 버킷의 공개 차단·HTTPS 강제·암호화·버전 관리](../s3/main.tf)와 [상태 버킷 분리](../../bootstrap/README.md)를 유지한다.

## 기존 demo에서 전환

아래 주소는 `module.network` 안의 상대 주소다. 기존 키와 인덱스를 그대로 사용하므로 주소 이전이나 상태 조작은 필요하지 않다.

| 구분 | 예상 변경 |
| --- | --- |
| 유지 | VPC, IGW, 서브넷 6개, public·data·workload 테이블, `aws_eip.nat[0]`, `aws_nat_gateway.this[0]`, `aws_route.workload[0]` |
| 생성 | `aws_eip.nat[1]`, `aws_nat_gateway.this[1]`, `aws_route_table.this["workload-1"]`, `aws_route.workload[1]`, `aws_vpc_endpoint.s3[0]` |
| 연결 변경 | `aws_route_table_association.this["workload-1"]`의 대상 테이블 |

NAT는 IGW 기본 경로를 기다린다. 워크로드 경로는 NAT를, 엔드포인트는 워크로드 경로의 테이블 ID를 참조한다. 서브넷 연결은 이 경로들을 준비한 뒤 진행한다. NAT가 모든 서브넷 연결을 기다리던 기존 의존성을 제거해 순환을 피했다.

## 승인 후 검증과 복구

1. **사전 대조** — 계정·리전·백엔드·CIDR·AZ 순서와 기존 EIP, 서브넷, 테이블 연결을 기록한다. NAT·EIP 할당량과 비용을 확인한다. [전체 저장 계획 검사](../node-access/README.md#적용-전-노드-sg-참조-검사)와 서비스별 검사를 거친다. 기존 NAT·EIP 교체, EKS·워커 교체, Kafka의 `workload_subnet_ids[0]` 변경, RDS·Redis 서브넷 그룹 변경 등 예상 밖 차이가 있으면 중단한다.
2. **전환** — 점검 시간을 확보한다. 두 번째 워크로드 테이블 전환으로 송신 IP가 바뀌고 [S3 경로 변경으로 기존 TCP 연결이 끊길 수 있다](https://docs.aws.amazon.com/vpc/latest/privatelink/vpc-endpoints-s3.html). 두 AZ에서 진행 중인 다운로드를 정리하고 재시도와 재연결을 준비한다. 기존 `aws:SourceIp` 조건이 있다면 엔드포인트 경유 요청에 맞는지 별도 검토한다.
3. **경로 확인** — 각 워크로드의 기본 경로와 송신 EIP, 두 퍼블릭 서브넷의 IGW 연결, 워커 등록과 DNS를 확인한다. 양쪽에서 모델 읽기와 미캐시 ECR 이미지 가져오기를 시험하고 ECR 인증·매니페스트와 S3 레이어 경로를 구분한다. public·data의 엔드포인트 미연결과 data의 외부 경로 부재도 확인한다.
4. **실패 시** — 후속 배포를 중단한다. 부분 생성된 NAT·EIP의 상태와 과금, 실제 서브넷 연결, 양쪽 경로, SG·네트워크 ACL과 버킷 정책을 대조한다. 원인 수정 또는 이전 경로 복구를 위한 새 전체 계획을 승인받는다. 복구 대상 경로의 정상 동작과 연결 전환을 확인하기 전에 사용 중인 NAT·EIP를 해제하지 않는다. 복구 후 양쪽 AZ의 송신·S3·이미지 가져오기와 잔존 비용을 다시 확인한다.
