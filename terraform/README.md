# 모두타 Terraform 네트워크

[폴더 구조 v3](../docs/infra-v3.md) · [후속 구현 체크리스트](../docs/infra-implementation-checklist.md)

서울 리전에서 환경마다 VPC 하나를 정의한다. 서울·대전은 같은 실행 환경에 있는 지자체다. 계정과 상태를 분리하는 단위는 `sandbox`와 `demo`다. **2027년 1월 12일 코드 동결 및 AWS 사용 승인 전에는 로컬 검사만 수행한다.**

## 로컬 검사

Terraform CLI 1.10 이상, 2.0 미만과 Bash가 필요하다. 저장소 루트에서 실행한다.

```sh
./scripts/check-terraform.sh
```

1. 전체 Terraform 파일의 형식을 검사한다.
2. AWS 공급자가 필요 없는 [주소 계산 모듈](modules/network/layout/)을 검증하고 예시 대역·잘못된 CIDR·중복 AZ 등 10개 사례를 테스트한다. 이 모듈만 검사하려면 `./scripts/check-terraform.sh --layout-only`를 실행한다.
3. 두 환경을 각각 임시 디렉터리에서 `init -backend=false -input=false -lockfile=readonly`로 초기화하고 `terraform validate`를 실행한다. 한 환경이 실패해도 나머지 환경을 검사하고 실패 상태를 반환한다.

공급자는 각 환경의 잠금 파일에 고정한 `hashicorp/aws` 6.25.0을 사용한다. 최초 설치에는 레지스트리 또는 미러가 필요하다. AWS 인증 정보, S3 상태 접근, 실제 AWS 실행 계획이 필요하지 않다. 로컬 검증으로 계정별 AZ 가용성, 할당량, 연결성은 확인할 수 없다.

## 네트워크와 비용 범위

| [네트워크 모듈](modules/network/) | 각 AZ에 하나씩 생성할 서브넷의 용도 | 인터넷 기본 경로 |
| --- | --- | --- |
| `public` | NAT 배치용. 인스턴스 공인 IP 자동 할당은 끈다. | 인터넷 게이트웨이 |
| `workload` | EKS·내부 ALB용. 내부 로드 밸런서 검색 태그는 이 계층에만 적용한다. | demo에서만 NAT |
| `data` | RDS·Redis용. 별도 라우팅 테이블을 사용한다. | 없음 |

- [sandbox](environments/sandbox/)는 사전 검증용이다. NAT와 탄력적 IP를 생성하지 않는다. 현재 구성으로 프라이빗 워커가 외부 레지스트리에 접속할 수 없으므로 EKS 연동 전 필요한 통신 경로를 확인한다.
- [demo](environments/demo/)는 [신청 견적](../README.md#공통-인프라)에 맞춰 첫 번째 AZ의 NAT Gateway 한 대를 공유하도록 설계했다. [단일 NAT의 장애 범위](https://docs.aws.amazon.com/vpc/latest/userguide/nat-gateway-basics.html)를 고려해 첫 AZ 장애 시 양쪽의 외부 통신 영향을 기록한다. 다른 AZ에서 NAT를 사용할 때의 전송 비용을 확인한다.
- 새 VPC의 기본 보안 그룹에는 허용 규칙을 두지 않는다. 전용 보안 그룹과 서비스별 허용 규칙은 대상과 포트가 확정되면 추가한다. 내부 ALB는 추후 Ingress로 관리한다.
- EKS와 데이터 서비스는 각각 `workload_subnet_ids`, `data_subnet_ids`를 참조할 수 있다. 현재 구성에는 워커, DB, WAF, 배포 작업이 포함되지 않는다.

## 승인 후 확인할 입력

| 입력 | 확인 기준 |
| --- | --- |
| `aws_account_id` | 환경별 승인 계정 ID 12자리. 공급자의 `allowed_account_ids`와 연결한다. |
| `vpc_cidr` | 다른 VPC 및 연결할 네트워크와 겹치지 않는 사설 IPv4 네트워크 주소. 현재 모듈은 /16부터 /20까지 허용한다. |
| `availability_zones` | 대상 계정에서 사용 가능한 서로 다른 서울 리전 AZ 두 개. 생성 후 순서를 바꾸면 서브넷이 교체될 수 있다. |
| S3 백엔드 | [상태 저장소 준비 기준](bootstrap/README.md)에 따라 환경별 버킷과 백엔드 계정을 확인한다. |

예를 들어 `10.42.0.0/16`을 입력하면 워크로드는 `10.42.0.0/18`과 `10.42.64.0/18`, 데이터는 `10.42.128.0/24`와 `10.42.129.0/24`, 퍼블릭은 `10.42.192.0/24`와 `10.42.193.0/24`로 분리된다. 테스트용 예시이며 실제 입력은 환경별로 승인받는다.

정상 배포 시 사용할 자격 증명과 상태 파일, 계획 파일은 Git에 올리지 않는다. 각 환경의 변경·교체·삭제 대상과 잔여 비용은 승인된 계정에서 따로 검토한다.
