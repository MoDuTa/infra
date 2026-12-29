# 모두타 Terraform

[폴더 구조 v3](../docs/infra-v3.md) · [구현 체크리스트](../docs/infra-implementation-checklist.md) · [상태 저장소](bootstrap/README.md) · [네트워크](modules/network/README.md) · [IAM](modules/iam/) · [EKS](modules/eks/) · [ALB Controller](modules/alb-controller/) · [노드 접근 정책](modules/node-access/) · [ECR](modules/ecr/) · [GitHub OIDC 발행 역할](modules/github-oidc-ecr/) · [모델 S3](modules/s3/) · [이관 원본 S3](modules/migration-s3/) · [RDS](modules/rds/) · [Redis](modules/redis/) · [Kafka](modules/kafka/)

**AWS 사용 승인 전에는 로컬과 CI에서 계정 연결 없이 정적 검사와 모의 시험만 수행한다.** 2027년 1월 12일 코드 동결은 개발 일정이다. 동결 전인 2026년 12월 29일과 2027년 1월 6일 시험은 조기 사용 계획이며 별도 승인이 필요하다. 서울·대전은 같은 환경의 지자체다. 계정·리전·입력과 S3 상태 설정은 환경별로 분리한다. **개인 AWS 프리티어 계정은 사용하지 않는다.** sandbox는 [로컬 검증 전용](#sandbox-검증-경계)이다. 아래 실제 구축·운영 절차는 승인된 교육기관 계정의 demo에만 적용한다.

| 상태 | 범위 |
| --- | --- |
| 코드 구현 완료 | 환경별 네트워크, IAM 역할 생성·재사용, 공유 EKS, 관리형 워커와 애드온, [Controller 전용 역할과 SG](#demo의-공유-내부-alb-연결), 노드 그룹별 데이터 접근 정책, 운영자 접근 설정, 서비스별 Private ECR, demo의 GitHub OIDC 발행 역할, 모델 전용 S3, 이관 원본 S3 모듈(환경 연결 전), RDS와 Redis, Kafka 전용 EC2·암호화 루트 볼륨·SG, 로컬 검사 |
| 로컬 검증 완료 | AZ별 NAT와 S3 게이트웨이 엔드포인트의 라우팅 테이블 연결, 공급자 없는 접근 정책, 모의 SG 연결·권한 추가와 회수, 합성 계획의 Kafka 축소·교체 차단, Controller 연결과 Ingress 라우팅 검사 |
| 팀 협의 대기 | 서비스별 실제 허용 조합과 운영 입력, 네임스페이스·배치 및 인증 방식 |
| 설계 완료 | 노드 선택 라벨과 Kustomize 연동 기준, HPA·Cluster Autoscaler 관리 범위, 일일 종료·복원 순서, 이미지·모델 발행과 AI 읽기 역할 분리, DB 사용자·세션·호출 제한 운영안 |
| 승인 및 AWS 검증 대기 | 계정 권한과 할당량, 실제 AZ·버전·이미지 및 통신 가능 여부, 관리 호스트와 복구 경로, 워커 등록·Pod Identity·DNS·확장 시험, TLS·Redis ACL·백업 복원, Kafka 설치·인증·이벤트 복구, 웹훅 TLS와 ALB 대상 등록·복구, STS와 ECR 허용·거부 시험 |

## 로컬 검사

[인프라 CI](../docs/infra-v3.md#인프라-ci)의 `Terraform / Validation`은 Terraform 1.17.3과 Python 3.11로 `./scripts/check-terraform.sh`를 옵션 없이 한 번 실행한다. 로컬에서 일부만 확인할 때 아래의 두 단축 옵션을 쓴다. CI는 공급자를 실행 중에만 임시로 캐시한다. 잠금 오류가 발생하면 두 환경의 AWS 6.25.0 해시와 대상 플랫폼(Linux AMD64, macOS ARM64, Windows AMD64)을 확인한다. CI에서 잠금 파일을 갱신하지 않는다.

Terraform CLI `>= 1.10.0, < 2.0.0`과 Bash가 필요하다. Terraform 검사에는 Python 3.7 이상도 필요하다. 별도 [Controller 및 Ingress 로컬 검사](../kubernetes/controller/README.md)의 도구와 버전을 확인하고 `ALB_SCHEMA_DIR`에 로컬 스키마 경로를 지정한다. 저장소 루트에서 실행한다.

```sh
./scripts/check-terraform.sh --layout-only
./scripts/check-terraform.sh --no-provider
./scripts/check-terraform.sh
./scripts/check-alb.sh
git diff --check
git diff --cached --check
```

- `--layout-only`는 전체 `terraform fmt -check -recursive -diff terraform`과 공급자 없는 [주소 계산](modules/network/layout/)의 초기화·검증과 주소 계산·AZ 테스트 16건을 실행한다.
- `--no-provider`는 위 절차에 이어 [노드 접근 정책](modules/node-access/tests/)을 공급자 없이 초기화·검증·시험한다. [EKS 교체](modules/eks/README.md#교체-회귀-검사), [노드 SG 참조](../scripts/test_node_access_changes.py), [RDS](../scripts/test_rds_changes.py)와 [Kafka 변경](../scripts/test_kafka_changes.py)은 합성 계획으로, [Kafka 수신 규칙](../scripts/test_kafka_ingress.py)은 합성 승인표와 SG 조회 결과로 검사한다. 단독 실행 명령은 `python3 -B scripts/test_eks_replacement.py`, `python3 -B scripts/test_node_access_changes.py`, `python3 -B scripts/test_rds_changes.py`, `python3 -B scripts/test_kafka_changes.py`, `python3 -B scripts/test_kafka_ingress.py`다.
- `check-terraform.sh` 전체 검사는 위 절차를 모두 수행하고 network, iam, eks, alb-controller, ecr, github-oidc-ecr, s3, migration-s3, rds, redis, kafka와 두 환경에서 `terraform init -backend=false -input=false -lockfile=readonly`, `terraform validate`, `terraform test`를 차례로 실행한다. 실패한 대상이 있어도 남은 대상을 검사하고 실패 상태를 반환한다.
- 모듈은 임시 복사본에 demo 잠금 파일을 빌려 쓰고 환경은 각각의 기존 파일을 읽는다. `TF_DATA_DIR`은 대상마다 분리한다. AWS 공급자 `6.25.0`의 첫 설치에는 Terraform Registry나 로컬 미러가 필요하다. AWS 자격 증명과 S3 연결은 필요 없다.
- [네트워크](modules/network/tests/)·[IAM](modules/iam/tests/)·[EKS](modules/eks/tests/)·[ALB Controller](modules/alb-controller/tests/)·[ECR](modules/ecr/tests/)·[발행 권한](modules/github-oidc-ecr/tests/)·[모델 S3](modules/s3/tests/)·[이관 원본 S3](modules/migration-s3/tests/)·[RDS](modules/rds/tests/)·[Redis](modules/redis/tests/)·[Kafka](modules/kafka/tests/)·[sandbox](environments/sandbox/tests/)·[demo](environments/demo/tests/)의 `mock_provider "aws"` 테스트는 가상 입력으로 계획을 검사한다. Terraform 1.10에서도 공급자 계산값을 확인할 수 있도록 라우팅 연결 ID, ECR 주소·ARN과 저장소별 발행 권한 회수, S3 리전·HTTP 거부 정책, RDS·Redis 주소와 전용 SG 연결, 스냅샷 회차 변경 전후 DB ID, Kafka EC2·볼륨·SG 출력, 워커 전용 SG 연결과 접근 회수 검사에 모의 공급자의 메모리 안에서 `command = apply`를 사용한다. 실제 AWS 실행 계획, 적용, 삭제는 수행하지 않는다.

## 이미지와 모델 저장소 활성화

`ecr`과 `model_s3`는 각각 기본 `null`이다. 실제 저장소는 demo의 기존 네트워크에 승인 후 추가한다. `eks`나 IAM 생성, sandbox의 `workload_egress_verified`와는 독립적이다. 기존 `allowed_account_ids`와 리전, `Project = MoDuTa`, `Environment`, `ManagedBy = Terraform` 태그를 상속한다. sandbox는 시드니, demo는 서울이다.

다음은 demo 입력 예시다. 단독 사용 시 원하는 블록만 지정한다. 서비스 목록, 접미사와 모델 경로는 운영 기본값이 아니다. 실제 값은 demo 사용 승인 후 정하고 커밋하지 않는다.

```hcl
ecr = {
  services = ["admin-web", "gateway", "rental-central", "rental-regional", "ai-backend"]
}

github_ecr_publisher = null

model_s3 = {
  bucket_suffix = "exampleonly01"
  model_prefixes = {
    seoul   = "models/seoul/"
    daejeon = "models/daejeon/"
    mileage = "models/mileage/"
  }
}
```

- 새 서버 서비스는 `ecr.services` 집합에 키를 추가한다. 서울·대전이 같은 이미지를 쓰면 키 하나를 공유한다. `ecr.repositories`에서 서비스별 URL·ARN·이름·레지스트리 ID를 확인한다.
- `model_s3`의 버킷 이름·ARN·리전과 `model_uris`를 모델 발행 및 실행 설정에 사용한다. 모델 버킷에 Terraform 상태를 보관하지 않는다. [상태 전용 버킷](bootstrap/README.md)은 별도로 준비한다.
- 비활성 저장소 출력은 `null`이다. 구축 후 입력 제거는 삭제 계획을 만들 수 있다. [ECR 정리](modules/ecr/README.md#보존과-정리)와 [버킷 폐기](modules/s3/README.md#버킷-폐기)를 먼저 확인한다. `ecr.untagged_expiry_days`와 `model_s3.abort_incomplete_multipart_upload_days`는 기본값이 없어 자동 정리를 하지 않는다. 모델 객체와 이전 버전은 만료시키지 않는다.

### 이미지 발행 권한과 후속 GitOps 연동

demo의 `github_ecr_publisher`는 기본 `null`이며 ECR 단독 구성에서는 역할을 만들지 않는다. EKS와 독립적으로 [demo 승인표](environments/demo/github-ecr-approvals/outputs.tf)를 코드 리뷰로 관리한다. backend 중앙 12종과 서울·대전 공용 지역 7종, admin-web 1종을 분리한다. 중앙과 지역 Rental은 별도 키다. `prediction`은 backend 소유이며 AI 추론 서버는 제외한다. [승인표 및 정책 회귀 시험](environments/demo/tests/github-ecr-inventory.tftest.hcl)은 실제 승인 모듈의 출력과 역할별 정책 JSON을 대조한다. [발행 요청](modules/github-oidc-ecr/README.md#승인과-입력)은 해당 GitHub 저장소에 승인된 ECR 키의 일부 또는 전부만 지정할 수 있다. 같은 계정의 기존 공급자 ARN을 재사용하거나, 공급자가 없을 때만 명시적으로 한 개를 생성한다. 역할별 출력은 역할 ARN과 실제 요청한 ECR ARN으로 제한한다. [권한 회수](modules/github-oidc-ecr/README.md#권한-회수)와 ECR 삭제를 별도로 검토한다.

| 주체 | 허용 범위와 배포 방식 |
| --- | --- |
| GitHub Actions 이미지 발행 | [승인된 ECR 저장소 ARN](modules/ecr/README.md#발행과-롤백-설계)에 푸시한다. 토큰 조회만 전체 리소스에 허용한다. CI에서 전체 커밋 SHA와 검사 결과를 검증하고 대상 서비스의 태그만 변경·복원한다. |
| GitHub Actions 모델 발행 | [모델별 객체 ARN](modules/s3/README.md#후속-최소-권한)에 조건부 쓰기를 사용한다. 모델만 변경하면 이미지 재빌드 없이 검증된 버전 경로만 변경·복원한다. |
| AI 서비스 실행 | EKS Pod Identity로 서비스 계정별 읽기 역할을 연결한다. 허용된 모델의 manifest와 파일만 읽고 체크섬을 대조한다. |

이미지 발행 역할은 GitHub 소유자·저장소 ID와 `main`을 확인한다. 서비스 저장소별 워크플로의 발행 활성화, 모델 발행·AI 읽기 역할 생성 및 연결, Argo CD 실환경 동기화는 별도 승인이 필요하다. 기존 EKS 워커의 `AmazonEC2ContainerRegistryPullOnly`와 CNI 역할을 유지한다.

## 데이터 계층 활성화

**기본값은 두 환경 모두 `rds = null`, `redis = null`이다.** 네트워크와 함께 원하는 블록만 입력한다. EKS, IAM, ECR, 모델 S3와 독립적으로 구성한다. 기존 리전·계정 제한, S3 상태와 공통 태그를 사용한다. 실제 사용 승인을 받기 전에는 예시를 적용하지 않는다.

| 환경 | [RDS PostgreSQL](modules/rds/) | [ElastiCache Redis OSS](modules/redis/) |
| --- | --- | --- |
| demo · 서울 | `db.t4g.medium` 한 대, Single-AZ, 50GiB | `cache.t4g.micro` Primary 한 대, Replica 없음 |
| sandbox · 시드니 모의 입력 | `instance_class`, `allocated_storage` 필수 | `node_type` 필수 |

demo 입력 예시다. 엔진 버전은 제안이며 사용자 그룹은 예시 이름이다. 실제로는 기본 전권 사용자를 교체한 기존 그룹을 확인해야 한다. 승인된 클라이언트가 없어 두 SG 모두 수신 규칙이 없다.

```hcl
rds = {
  engine_version = "16"
}

redis = {
  engine_version = "7.1"
  user_group_id  = "example-demo-sessions"
}
```

sandbox는 [별도 사양을 지정한 모의 입력](environments/sandbox/tests/data.tftest.hcl)을 참고한다. [demo 조합 검사](environments/demo/tests/data.tftest.hcl)와 같이 두 모듈을 함께 켜도 자동으로 EKS 접근이 열리지 않는다.

### 데이터 계층 검증과 운영

- **배포 전 필수** — AWS 사용 승인 이후 일반 배포에서는 [RDS 전체 저장 계획 검사](modules/rds/README.md#배포-전-필수-변경-검사)를 통과한 동일 계획만 검토한다. 기존 용량의 10% 미만 증설·축소 및 실제 백업 시간 중복을 차단한다. 생성 시에는 리전별 배정 구간에 연속 30분을 확보한다.
- [PostgreSQL 실행·마이그레이션 권한](modules/rds/README.md#계정-발급과-권한-시험-기준)을 분리하고 다른 서비스·지자체 접근 거부를 복원 후에도 재검증한다.
- Redis는 전용 `redis7` 그룹과 `noeviction`을 사용한다. [권한표와 장애 시험](modules/redis/README.md#용도별-접근-권한)에서 메모리 부족 시 로그인·인증번호 한도 증가 실패와 세션 검증 후 대여 사전 조회 장애를 구분한다.
- F-TNT-13·D-TNT-14에 따라 Tenant만 Redis의 지자체 상태를 갱신하고 지도 조회에서 참고한다. 일반 지도·검색 캐시는 제외한다. Rental과 Billing은 각각 자체 사본으로 대여와 이용권 구매 가능 여부를 판단한다.

### 애플리케이션 접근 승인

- 두 모듈은 `module.network.vpc_id`와 `module.network.data_subnet_ids`로 각각 전용 서브넷 그룹과 SG를 구성한다. 기존 AZ 검증과 데이터 경로 격리를 유지한다. 인터넷 경로, 관리 IP, VPC 전체 CIDR을 추가하지 않는다.
- 각 블록 안에 별도의 `client_security_group_ids` 맵을 지정한다. 예를 들어 RDS에만 `rental` 키와 승인된 앱 SG ID를 지정하면 해당 SG에서 TCP 5432만 허용한다. Redis는 따로 승인한 SG에서 TCP 6379만 허용한다. 서비스 이름이 규칙의 고정 키이므로 ID는 계획 이후 결정될 수 있다. SG 소유자·VPC·실제 연결 대상·송신 규칙을 대조한다.
- 같은 환경에서 EKS가 켜지면 두 허용 목록을 `cluster_security_group_id` 값과 비교해 공용 SG 입력을 거부한다. 계획 시 ID가 미확정이어도 각 수신 규칙의 `precondition`에서 생성 전에 차단한다. EKS가 없으면 공용 SG 비교 대상은 `null`이다. 다른 SG의 소유권과 전용 여부는 별도 확인한다. [AWS 지원 조건](https://docs.aws.amazon.com/eks/latest/userguide/security-groups-for-pods.html)에 따라 `t3.large`와 `t3.medium`은 Pod별 SG를 지원하지 않는다.

### 노드 그룹별 데이터 접근

두 환경이 각각 `node_data_access = {}`로 시작한다. 기본 설정은 전용 노드 SG나 수신 규칙을 추가하지 않는다. 기존 서비스별 수동 SG는 유지한다. [모의 입력과 접근표](modules/node-access/)는 운영 승인을 의미하지 않는다.

- EKS와 대상 서비스를 활성화한 환경에서만 `central`·`seoul`·`daejeon`별로 `rds`, `redis`, `kafka`를 선택한다. `ai`와 `platform`은 거부한다. [워커 시작 템플릿](modules/eks/node-groups.tf)은 공용 SG를 유지하고 요청한 역할의 전용 SG를 추가한다. 대상 서비스는 전용 SG에서 오는 TCP 5432·6379·9092 중 자기 포트만 허용한다.
- 세 서비스 모두 `eks-node-central`, `eks-node-seoul`, `eks-node-daejeon`을 수동 키로 사용할 수 없다. 역할 제거 뒤 수동 이름을 바꿔 이전 ID를 남긴 경우도 [적용 전 노드 SG 참조 검사](modules/node-access/README.md#적용-전-노드-sg-참조-검사)로 차단한다.
- `역할 = []`로 연결을 준비하고 승인한 목적지만 추가한다. 회수 시에는 수신 규칙을 먼저 제거하고 역할 키를 나중에 뺀다. [워커 교체와 롤백](modules/node-access/README.md#승인-후-추가회수와-복구)을 검토한다. Pod의 실제 송신 ENI, NetworkPolicy, 서비스별 계정·ACL과 인증을 함께 확인한다.
- 향후 Pod별 SG가 필요하면 지원 인스턴스 변경 비용과 VPC CNI 버전·Pod ENI 설정, VPC 리소스 컨트롤러 권한, 트렁크·브랜치 ENI, IP 여유, SecurityGroupPolicy 선택자와 송신 경로를 별도로 검토한다.

### 시험일 운영 기준

시험은 2026년 12월 29일과 2027년 1월 6일·13–15일·19–21일, 매일 09:00–18:00 KST로 계획한다. 1월 19–20일에 부하·복구 시험 18시간, 나머지 6일에 구축·통합 시험 54시간을 배정한다. 첫 시작부터 마지막 종료까지 561시간 중 시험은 72시간, 공백은 489시간이다. [일자별 절차](../README.md#시험일별-종료와-복원)와 아래 모듈 절차는 승인 후 수행할 운영안이다. 자동 종료나 삭제 작업은 구현하지 않았다.

- **`rds = null`은 삭제 계획이다.** 정지할 때는 구성을 유지한다. 반납과 Outbox, DB 연결 상태를 확인한 뒤 [일일 정지와 복원](modules/rds/README.md#일일-정지와-복원)을 따른다. [최종 폐기](modules/rds/README.md#최종-폐기와-복구)는 삭제 보호를 유지한 채 모든 역할의 RDS 접근부터 회수·검증한다. 보호 해제와 실제 삭제는 각각 별도 승인을 받고, 중단 시 DB 상태에 따라 보호를 복구한다. DB 단독 교체·복원 뒤에는 [최종 스냅샷 회차](modules/rds/README.md#최종-스냅샷-회차)를 갱신한다.
- **`redis = null`도 삭제 계획이다.** [초기화 시험](modules/redis/README.md#초기화-시험)에서는 Redis를 유지한 채 먼저 모든 역할의 Redis 접근만 별도로 회수한다. [시험 종료와 재개](modules/redis/README.md#시험-종료와-재개)에 따라 보존 시험과 초기화 시험을 구분하고 기존 세션 거부와 호출 제한을 확인한다.
- 72시간 기준 세전 견적은 RDS 13.89 USD, Redis 1.73 USD다. RDS 견적은 gp2, 구현은 gp3이므로 사용 전 사양과 금액을 다시 확인한다. 첫 공백 183시간은 [RDS 연속 정지 한도](modules/rds/README.md#일일-정지와-복원)를 넘는다. 자동 재시작 비용, [Secrets Manager 요금](https://aws.amazon.com/secrets-manager/pricing/), 정지 중 스토리지, 백업·최종 스냅샷, 복원용 임시 자원, 시험 사이의 노드 유지 및 기동 지연을 별도 점검한다.

## Kafka 활성화

두 환경의 기본값은 `kafka = null`이다. EKS·IAM·RDS·Redis·ECR·모델 S3와 독립적으로 켠다. [환경별 입력과 운영 절차](modules/kafka/)를 먼저 검토한다. 아래는 입력 구조로, 자리표시자를 승인된 리전별 AMI ID로 바꾸기 전에는 검증에 실패한다.

```hcl
# demo 전용 예시. 클라이언트 수신은 기본 차단한다.
kafka = {
  ami_id = "<승인된 서울 AMI ID>"
}
```

- demo는 `t3.medium` 한 대와 암호화 gp3 루트 30GiB를 사용한다. [sandbox 모의 입력](environments/sandbox/tests/kafka.tftest.hcl)에서는 `instance_type`과 `volume_size`도 필수다.
- 승인 후 지정한 AMI만 해당 리전에서 조회한다. 실환경에는 `ec2:DescribeImages` 권한이 필요하다. 로컬 검사는 [공통 모의 AMI](modules/kafka/tests/ami.tfmock.hcl)를 사용한다. 실제 설치와 통신은 검증 대기다.
- `client_security_group_ids`는 서비스별 전용 SG 맵이다. 사설 TCP 9092만 검토하며 공용 EKS SG는 거부한다. [노드 그룹별 데이터 접근](#노드-그룹별-데이터-접근)은 별도 입력으로 지정한다. 전용 SG와 클라이언트 인증 준비 전에는 빈 맵을 유지한다.
- sandbox와 demo 모두 전용 SG는 일반 신규 송신을 허용하지 않지만 허용된 연결의 응답과 VPC Resolver DNS 질의는 가능하다. 활성화 전 [송신과 DNS 정책](modules/kafka/README.md#송신과-dns-정책)을 확인한다.
- 일반 배포는 [Kafka 전체 저장 계획 검사](modules/kafka/README.md#배포-전-루트-볼륨-검사)를 통과한 동일 파일만 검토한다. 루트 축소, EC2 삭제·교체, 외부 삭제 후 재생성, 용량 미확정 등 검사 실패 시 중단한다.
- **입력 제거·`null` 전환과 EC2 교체는 기존 루트 볼륨까지 삭제한다.** [중지 후 재사용](modules/kafka/README.md#재시작과-폐기) 시 입력을 유지한다. 전체 시험 후에는 모든 역할의 Kafka 접근만 먼저 별도로 회수하고 [승인된 최종 폐기](modules/kafka/README.md#승인된-최종-폐기)에서만 예상한 Kafka 삭제로 인한 코드 1을 별도 심사한다. 전체 변경을 대조하고 지정 승인자가 승인한 SHA-256과 일치하는 저장 계획만 사용한다. 코드 2는 예외가 없다.

## 환경별 네트워크와 활성화

| 환경 | 설정 리전 | S3 키 | NAT / EIP / S3 게이트웨이 엔드포인트 | IAM과 EKS 기본값 | 용도 |
| --- | --- | --- | --- | --- | --- |
| [sandbox](environments/sandbox/) | Sydney `ap-southeast-2` | `moduta/sandbox/terraform.tfstate` | 0 / 0 / 0 | 비활성 | 로컬 모의 시험 전용. S3 백엔드 미사용 |
| [demo](environments/demo/) | Seoul `ap-northeast-2` | `moduta/demo/terraform.tfstate` | 2 / 2 / 1 | 비활성 | 교육기관 승인 후 구축·통합·부하·복구 시험 |

- 로컬에서는 AWS에 접속하지 않고 정적 검증과 모의 테스트를 수행한다.
- 환경별 `main.tf`의 고정 리전을 공급자와 network·iam에 전달하며 EKS는 같은 공급자를 상속한다. 지자체 이름은 AWS 위치와 무관하다.

[네트워크 모듈](modules/network/README.md)은 환경별 VPC 하나에 두 AZ를 사용하고 각 AZ에 세 계층의 서브넷을 하나씩 만든다. 서브넷은 두 환경 모두 6개이고 명시적으로 관리하는 라우팅 테이블은 sandbox 3개, demo 4개다. 모든 서브넷의 공인 IP 자동 할당은 꺼져 있다. 기본 SG의 수신·송신 허용 규칙은 비워 둔다.

| 계층 | 용도 | 인터넷 기본 경로 |
| --- | --- | --- |
| `public` | 두 AZ가 라우팅 테이블 한 개를 공유. demo에서 AZ마다 NAT Gateway 한 개와 EIP 한 개를 연결 | 인터넷 게이트웨이 |
| `workload` | EKS·내부 ALB·Kafka 전용 EC2. 내부 로드 밸런서 검색 태그는 이 계층에만 적용 | sandbox는 없음. demo는 [같은 AZ의 NAT](https://docs.aws.amazon.com/vpc/latest/userguide/nat-gateway-basics.html)로 송신하며 다른 AZ로 자동 전환하지 않음 |
| `data` | 두 AZ의 데이터 서브넷이 라우팅 테이블 한 개를 공유. S3 엔드포인트 연결 없음 | 없음 |

예를 들어 `10.42.0.0/16`을 입력하면 워크로드는 `10.42.0.0/18`과 `10.42.64.0/18`, 데이터는 `10.42.128.0/24`와 `10.42.129.0/24`, 퍼블릭은 `10.42.192.0/24`와 `10.42.193.0/24`로 분리된다. 기존 `vpc_id`, `workload_subnet_ids`, `data_subnet_ids`와 검사용 `nat_gateway_count`를 유지하고 `s3_gateway_endpoint_count`를 네트워크 모듈 출력에 추가했다. Kafka가 사용하는 첫 워크로드 서브넷을 유지하려면 승인받은 `availability_zones`의 순서를 바꾸지 않는다.

### demo의 S3와 ECR 경로

- demo의 워크로드 라우팅 테이블 두 개만 `com.amazonaws.ap-northeast-2.s3` 게이트웨이 엔드포인트 한 개를 공유한다. 모델 버킷 활성화 여부와 무관하게 구성한다. 같은 리전의 S3 모델과 [ECR 이미지 레이어](https://docs.aws.amazon.com/AmazonECR/latest/userguide/vpc-endpoints.html) 다운로드는 NAT를 거치지 않는다.
- ECR 인증·API·매니페스트 조회와 GitHub·Argo CD의 Git 조회, 외부 API 요청은 각 AZ의 NAT 경로를 사용한다. 인터페이스 엔드포인트는 생성하지 않는다. [엔드포인트 기본 정책](https://docs.aws.amazon.com/vpc/latest/privatelink/vpc-endpoints-access.html)을 사용하며 기존 IAM·버킷 정책과 SG 규칙을 유지한다.
- 사용 승인 후 전체 계획에서 기존 NAT·EIP와 서브넷 및 하위 자원의 교체 여부를 확인한다. 라우팅 테이블 연결 전환과 [S3 경로 변경 시 기존 TCP 연결 중단](https://docs.aws.amazon.com/vpc/latest/privatelink/vpc-endpoints-s3.html)에 대비해 점검 시간을 확보하고 두 AZ에서 재연결을 시험한다.

### sandbox 검증 경계

시드니 리전과 계정 제한, [백엔드 키](environments/sandbox/backend.tf)는 환경 분리를 검사하기 위해 유지한다. [EKS 모의 시험](environments/sandbox/tests/environment.tftest.hcl)에서만 `workload_egress_verified = true`로 워커가 ECR·S3·EC2·EKS Auth에 접근할 수 있는 조건을 가정한다. 기본값은 `false`다. 이 값은 경로를 만들거나 연결을 진단하지 않는다.

**로컬 전용은 운영 방침이다.** EKS 입력 조건과 유료 NAT 차단은 개별 구성의 제약이며, sandbox 루트에는 모든 AWS API 호출을 차단하는 장치가 없다. 실제 자격 증명이나 백엔드 설정을 전달하지 않는다. `init -backend=false`도 공급자의 실환경 실행을 막지 못하므로 정적 검사와 `mock_provider` 테스트만 수행한다.

## demo의 공유 내부 ALB 연결

- **비활성** — `alb_controller = null`이 기본값이다. Controller 전용 권한·SG·Pod Identity 연결과 추가 워커 SG가 없고 환경 출력도 `null`이다. sandbox는 이 기능을 호출하지 않는다.
- **활성** — demo에서 `eks`를 구성하고 `alb_controller = { create_role = true }`로 [Controller 전용 역할](modules/alb-controller/README.md)을 생성한다. 재사용하려면 `create_role`을 생략하고 `alb_controller.existing_role_arn`에 같은 계정의 승인된 전용 역할을 지정한다. 기존 `eks.create_roles`는 클러스터·워커·CNI 역할만 제어한다. 기존 CNI 연결과 `node_data_access = {}`를 유지한다.
- **출력** — `alb_controller`의 `cluster_name`, `region`, `vpc_id`, `workload_subnet_ids`, `security_group_id`, `role_arn`을 실제 계정과 대조한 뒤 승인된 JSON을 저장소 밖에 보관한다. `security_group_id`는 ALB에 연결할 SG다. 중앙 워커 대상 SG ID를 대신 넣지 않는다.
- **영향** — 중앙 워커에 대상 SG를 추가·제거하면 시작 템플릿 변경으로 워커가 교체될 수 있다. ALB 전용 SG 수신은 차단하고 대상 SG로 TCP 8080·3000만 허용한다. 데이터 서비스 승인을 추가하지 않는다.
- **소유권** — [Controller](../kubernetes/controller/README.md)가 [Ingress 두 개](../kubernetes/ingress/README.md)를 읽어 공유 내부 ALB 한 개와 리스너·대상 그룹을 관리한다. Terraform은 이 자원이나 Kubernetes 객체를 생성하지 않는다.

## 승인 후 입력과 순서

1. `aws_account_id`는 승인된 12자리이며 공급자의 `allowed_account_ids`에 연결된다. [백엔드](bootstrap/README.md)의 버킷과 허용 계정은 demo에만 설정한다. `vpc_cidr`은 다른 네트워크와 겹치지 않는 정렬된 사설 IPv4 /16~20을 사용한다. `availability_zones`에는 해당 계정과 리전에서 사용 가능한 서로 다른 [표준 AZ](https://docs.aws.amazon.com/global-infrastructure/latest/regions/aws-availability-zones.html) 두 개를 확인해 순서대로 지정한다. 테스트의 AZ는 예시다. 순서를 바꾸면 서브넷이 교체될 수 있다.
2. `eks`를 생략하거나 `null`로 두면 IAM과 EKS를 생성하지 않는다. 먼저 VPC와 운영자의 사설 접속 경로를 확인한다. 관리 호스트·VPN·공개 API는 생성하지 않는다. EKS 활성화 시 `eks.admin_role_arn`과 `eks.operator_security_group_id`로 설치·복구 전용 IAM 역할과 관리 호스트 SG를 지정한다. [관리자 접근 절차](modules/eks/README.md#관리자-접근과-장애-복구)를 따른다.
3. **IAM 직접 생성**은 `eks.create_roles = true`와 `existing_role_arns` 생략, **기존 역할 재사용**은 `eks.create_roles = false`와 `eks.existing_role_arns`의 `cluster`·`node`·`cni` ARN 세 개를 함께 사용한다. [두 방식의 모의 입력](environments/demo/tests/environment.tftest.hcl)을 참고한다. 재사용할 역할의 신뢰·권한은 [IAM 표](modules/iam/README.md)로 대조한다. 클러스터 권한, 워커의 ECR 다운로드와 CNI의 ENI 관리 권한을 분리한다.
4. [Service CIDR](modules/eks/README.md#최초-생성-전-service-cidr-확인)은 기본 후보 `10.100.0.0/16`, `172.20.0.0/16`과 VPC·서브넷·관리망·VPN·피어링·향후 연결망을 대조한다. 충돌 시 최초 생성 전에 `eks.service_ipv4_cidr`를 지정한다. 외부망은 자동 검사하지 않으며 이후 변경은 클러스터 교체 위험이 있다.
5. `eks.kubernetes_version`, `eks.addon_versions`, `eks.node_group_scaling`은 선택 입력이다. [EKS 기본값과 버전 확인](modules/eks/README.md)을 참조한다. 환경 출력에는 네트워크 ID 세 종류와 `eks`, `ecr`, `model_s3`, `rds`, `redis`, `kafka`가 있고 demo에는 `alb_controller`와 `github_ecr_publisher`도 있다. 비활성 모듈의 출력은 `null`이다.
6. 배포 주체의 역할 생성·태깅·정책 연결 또는 기존 역할 사용 권한, `iam:PassRole`, 필요 시 서비스 연결 역할 생성, EKS·Access Entry·애드온·Pod Identity 연결, EC2 시작 템플릿·인스턴스·SG·태그, ASG 태그 관리 권한을 확인한다. SCP·권한 경계와 EBS 암호화 키 정책, 두 AZ의 IP 여유·EC2 vCPU·ENI 할당량도 확인한다.
7. [ALB 연결](#demo의-공유-내부-alb-연결)을 사용한다면 승인한 출력으로 Controller와 Ingress를 각각 렌더링한다. 플랫폼 워커와 Pod Identity Agent, cert-manager 및 웹훅 인증서, Controller 순으로 준비 상태를 확인한다. [대상 Service, Ingress, TargetGroupBinding, 애플리케이션 Pod](../kubernetes/ingress/README.md) 순서로 등록하고 대상을 검증한다. CloudFront·WAF·VPC Origin과 전용 SG 수신 허용은 후속 작업이다. 제거 시에는 먼저 Ingress와 관련 finalizer·AWS 자원을 정리하고 Controller와 전용 권한을 해제한다.

클러스터 교체 계획이 보이면 일반 변경을 중단하고 [동일 이름의 EKS 클러스터 교체](modules/eks/README.md#동일-이름의-eks-클러스터-교체) 절차를 검토한다. 이미 구축한 환경의 `eks` 입력을 제거하면 관리 대상이 삭제될 수 있다. 일일 정지는 [그룹별 종료·복원 절차](modules/eks/README.md#자동-확장과-일일-운영-설계)를 따른다. 승인된 실제 입력, 자격 증명, 상태와 실행 계획 파일은 커밋하지 않는다.

## 공개 견적과 실제 비용

[v0.45 서울 리전 공개 견적](../README.md#비용-관리)은 EC2·EBS 47.81 USD(구축·통합 29.28 USD, 부하·복구 18.53 USD)와 공통 인프라 219.97 USD를 더해 **세전 267.78 USD**다. demo의 관리형 그룹은 중앙·서울·대전·플랫폼 t3.large와 AI t3.medium, 그룹당 초기 1대·상한 2대, gp3 30GiB다. 워커 5~10대에 별도 Kafka 1대를 합쳐 EC2 6~11대다.

EC2·RDS·Redis는 시험 72시간, EKS 제어 영역·내부 ALB·NAT Gateway 2개·공인 IPv4 2개는 월 730시간 기준이다. 워커를 0대로 줄여도 NAT와 할당한 EIP의 비용은 계속 발생한다. 월 기준 금액에 공백 시간을 중복 합산하지 않는다. Terraform은 사용 시간을 제한하거나 NAT를 자동 삭제하지 않는다.

ECR 10GB와 S3 Standard 100GB는 비용 산정 기준이다. 이미지·모델 버전 누적량, 미완료 업로드, AZ 간 전송과 NAT 처리량, 업데이트 중 임시 워커와 볼륨, 시험 외 가동 시간과 Kafka EBS 보존을 따로 확인한다. 관리 호스트 등 견적 외 자원은 도입 전에 별도 승인을 받는다.
