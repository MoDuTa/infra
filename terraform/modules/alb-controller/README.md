# demo 내부 ALB의 권한과 보안 그룹

[demo 루트](../../environments/demo/main.tf) · [역할과 연결](iam.tf) · [권한 정책](policy.tf) · [보안 그룹](security.tf) · [Controller 설치](../../../kubernetes/controller/README.md) · [Ingress와 복구](../../../kubernetes/ingress/README.md)

교육기관에서 승인한 서울 demo의 공유 EKS에만 연결한다. 개인 프리티어 계정은 사용하지 않는다. sandbox는 로컬 검증 전용이며 이 모듈을 호출하지 않는다.

## 생성과 재사용

Controller는 클러스터 설치 후 선택적으로 추가하므로 [기존 IAM 모듈](../iam/)의 cluster·node·cni 역할과 분리했다. [EKS 모듈](../eks/)에서 클러스터와 중앙 워커의 대상 SG를 만들고 이 모듈이 해당 출력을 참조한다. EKS에는 활성화 여부만 입력하므로 Controller 출력으로 돌아가는 의존성이 없다.

| demo의 `alb_controller` 입력 | 효과 |
| --- | --- |
| `null` 또는 생략 | 기본값. 전용 리소스가 없고 출력도 `null` |
| `{ create_role = true }` | 전용 역할 `moduta-demo-alb-controller`와 인라인 정책 `internal-alb` 생성 |
| `{ existing_role_arn = … }` | 같은 계정의 승인된 전용 역할을 사용. 역할과 정책을 변경하지 않음 |

두 활성 모드 모두 EKS가 필요하다. 클러스터·워커·CNI·관리자 역할 이름과 중복되면 안 된다. 재사용할 역할은 신뢰 정책, 부여된 권한과 권한 경계, 다른 주체의 사용 여부를 별도 대조한다. ARN 형식 검증만으로는 이를 확인할 수 없다. 생성 모드에서 같은 역할의 ARN을 재사용 모드로 입력하면 기존 관리 역할이 삭제될 수 있으므로 소유권 이전을 사전에 검토한다.

- 기존 Pod Identity Agent를 사용한다. [신뢰 정책](https://docs.aws.amazon.com/eks/latest/userguide/pod-id-role.html)은 `pods.eks.amazonaws.com`의 `sts:AssumeRole`과 `sts:TagSession`에 한정한다. [세션 태그](https://docs.aws.amazon.com/eks/latest/userguide/pod-id-abac.html)를 유지하고 계정과 리전을 포함한 클러스터 ARN, `kube-system`, `aws-load-balancer-controller`를 모두 대조한다.
- 전용 Pod Identity Association을 만들고 IRSA나 워커 역할에 권한을 추가하지 않는다. 기존 `aws-node`의 CNI 연결도 유지한다. 해당 ServiceAccount로 Pod를 만들거나 변경할 수 있는 주체를 신뢰할 수 있는 배포 담당자로 제한한다.
- 모듈은 `role_arn`과 `security_group_id`를 반환한다. demo 출력 `alb_controller`에는 클러스터 이름·리전·VPC ID·워크로드 서브넷 ID도 포함된다. 승인된 출력만 렌더링 입력으로 전달한다.

## v3.8.0 권한 범위

[공식 릴리스](https://github.com/kubernetes-sigs/aws-load-balancer-controller/releases/tag/v3.8.0)의 [상용 리전 IAM 정책](https://github.com/kubernetes-sigs/aws-load-balancer-controller/blob/v3.8.0/docs/install/iam_policy.json)에서 중복을 제외한 82개 작업 중 39개를 사용한다. 원본 SHA-256은 `9b0312b44e72f940570984b72d4f28b964dc8526cbb5ddd58033a5e8541a6b3d`다. 업그레이드 시 공식 정책과 실제 사용 API, [회귀 검사 목록](tests/controller.tftest.hcl)을 함께 대조한다.

| 구분 | 허용 기준 |
| --- | --- |
| 조회 | VPC·서브넷·AZ·경로·SG·노드·네트워크 인터페이스와 ALB·리스너·규칙·대상 상태 조회. 개별 ARN을 지정할 수 없는 Describe 작업만 `Resource = "*"`를 사용하고 요청 리전을 서울로 제한 |
| 서비스 연결 역할 | [ELB 최초 생성](https://docs.aws.amazon.com/elasticloadbalancing/latest/userguide/elb-service-linked-roles.html)에 필요한 동일 계정의 `AWSServiceRoleForElasticLoadBalancing` ARN과 ELB 서비스명만 허용 |
| 생성 | 서울의 해당 계정에 속한 ALB, HTTP 리스너, 규칙 및 대상 그룹으로 ARN 범위를 제한. 내부 스킴, 전용 SG, 두 workload 서브넷만 허용 |
| 변경·삭제 | [클러스터와 그룹 소유 태그](https://github.com/kubernetes-sigs/aws-load-balancer-controller/blob/v3.8.0/pkg/deploy/tracking/provider.go) 두 개가 모두 일치해야 함. SG 또는 서브넷 변경도 생성과 같은 범위로 제한 |

[ELB 작업별 권한](https://docs.aws.amazon.com/service-authorization/latest/reference/list_elb-v2.html)과 [조건 키](https://docs.aws.amazon.com/elasticloadbalancing/latest/userguide/security_iam_service-with-iam.html)를 기준으로 SG와 서브넷 키의 존재와 모든 값을 검사한다. 서브넷 수와 AZ 배치는 별도로 대조한다. `elbv2.k8s.aws/cluster`와 `ingress.k8s.aws/stack`의 값은 둘 다 `moduta-demo`다. 생성 요청에 두 태그가 필요하며 기존 리소스의 두 태그는 덮어쓰거나 제거할 수 없다. 리스너와 규칙에도 태그를 붙이는 `ListenerRulesTagging` 기본값을 유지한다.

Controller에 EC2 SG 변경, NLB 비밀키, ACM, Cognito, WAF·Shield, 용량 예약 또는 IPAM 풀 변경 권한은 부여하지 않는다. 기능을 켜거나 외부 관리 태그를 변경하기 전에 권한을 다시 검토한다. 태그 조건만으로 ALB 개수나 IngressGroup 참여자를 강제할 수 없으므로 [배포 권한과 그룹 참여 제한](../../../kubernetes/ingress/README.md#렌더링과-접근-통제)을 함께 확인한다.

## SG 소유권과 승인 후 점검

| 출발지 | 목적지 | 허용 범위 |
| --- | --- | --- |
| 외부 및 VPC 내부 | ALB 전용 SG | 수신 규칙 없음. HTTP 80 리스너만으로 접근이 열리지 않음 |
| ALB 전용 SG | central 워커의 대상 전용 SG | TCP 8080 Gateway와 TCP 3000 관리자 웹. 상태 확인도 같은 포트 |
| EKS 제어 영역 | platform의 Controller Webhook | 기존 EKS 관리 SG의 자체 통신으로 Service 443의 대상 포트 9443에 연결 |

1. 승인 후 기존 리소스 교체 여부와 중앙 워커 시작 템플릿의 SG 변경, 순차 교체 중 여유 용량을 확인한다. 기존 CNI 방식에서 Pod IP가 대상 SG가 연결된 워커 네트워크 인터페이스를 사용하는지 확인한다. SG는 같은 워커의 같은 포트를 쓰는 다른 Pod를 구별하지 못한다.
2. ALB 전용 SG는 Terraform의 인라인 규칙만 사용해 전체 수신·송신 목록을 관리한다. 대상 SG는 EKS 모듈이 만들고 이 모듈의 개별 수신 규칙 두 개만 연결한다. [같은 SG에서 규칙 관리 방식을 혼용하지 않는다](https://github.com/hashicorp/terraform-provider-aws/blob/v6.25.0/website/docs/r/security_group.html.markdown). Controller의 백엔드 SG 자동 관리도 끈다.
3. Ingress 배포 전과 SG 변경 직후 각 SG의 실제 수신·송신 전체를 모든 페이지에서 조회해 위 표와 대조한다. 대상 전용 SG 자체의 송신 규칙은 없다. 수동 규칙이나 다른 SG의 허용 범위는 개별 Terraform 규칙만으로 차단되지 않는다. [여러 SG의 규칙이 합쳐지므로](https://docs.aws.amazon.com/vpc/latest/userguide/security-group-rules.html) ALB와 워커에 연결된 SG 목록도 확인한다. 누락·초과·조회 실패 시 배포를 보류한다.
4. AWS 승인 후 Pod Identity 자격 획득, 태그 생성·변경, 대상 등록과 해제, 리스너 우선순위 변경, Webhook TLS 및 실제 상태 확인을 시험한다. 로컬 모의 검사로 IAM의 실제 허용 결과나 가용성은 확정할 수 없다. 거부 시 작업명·대상 ARN·태그와 클러스터 설정을 확인하고 광범위한 정책을 붙이지 않는다.
5. [향후 VPC Origin 연결](../../../kubernetes/ingress/README.md#후속-외부-연결)은 별도 승인을 거쳐 ALB 전용 SG의 인라인 수신 목록만 변경한다. 제거 시 Controller와 전용 역할을 유지한 채 Ingress 및 관련 AWS 자원과 Finalizer 정리를 먼저 확인한다. 사용 중인 SG나 권한을 먼저 제거하면 연결 해제와 삭제가 지연될 수 있다.
