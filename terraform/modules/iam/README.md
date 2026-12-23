# EKS IAM 역할

[환경 설정](../../README.md)에서 EKS를 활성화할 때만 이 모듈을 호출한다. 같은 계정에서도 역할 이름은 `moduta-<환경>-eks-<키>`로 구분한다. 역할별 신뢰 정책과 아래 AWS 관리형 정책 연결을 구현했다. sandbox는 로컬 모의 시험에만 사용한다. 실제 계정의 권한과 Pod 인증은 교육기관의 demo 사용 승인 후 검증한다.

| 키와 책임 | 신뢰 주체 | AWS 관리형 정책 |
| --- | --- | --- |
| [cluster](https://docs.aws.amazon.com/eks/latest/userguide/cluster-iam-role.html) · EKS 제어 플레인의 네트워크 등 AWS 자원 관리 | `eks.amazonaws.com` | `AmazonEKSClusterPolicy` |
| [node](https://docs.aws.amazon.com/eks/latest/userguide/create-node-role.html) · EC2 워커의 kubelet, Pod Identity Agent, 이미지 다운로드 | `ec2.amazonaws.com` | `AmazonEKSWorkerNodePolicy`, [AmazonEC2ContainerRegistryPullOnly](https://docs.aws.amazon.com/aws-managed-policy/latest/reference/AmazonEC2ContainerRegistryPullOnly.html) |
| [cni](https://docs.aws.amazon.com/eks/latest/userguide/add-ons-iam.html) · IPv4 VPC CNI의 ENI 및 Pod IP 관리 | `pods.eks.amazonaws.com` | `AmazonEKS_CNI_Policy` |

워커에는 이미지 업로드 권한이나 CNI 정책을 연결하지 않는다. 세 역할 모두 범용 관리자 정책과 장기 키를 만들지 않는다. AWS 관리형 정책 자체의 리소스 범위와 변경 이력은 사용 승인 시 확인한다. 운영자의 Kubernetes 권한은 [EKS 모듈](../eks/)의 별도 Access Entry에서 부여한다.

## 입력 및 출력

| 입력 | 제약 |
| --- | --- |
| `environment` | `sandbox` 또는 `demo`. [EKS 모듈](../eks/)의 이름 `moduta-<환경>`과 일치해야 한다. |
| `aws_region` | 환경 루트가 공급자와 같은 리전을 전달한다. sandbox는 `ap-southeast-2`, demo는 `ap-northeast-2`로 제한한다. |
| `aws_account_id` | 대상 계정 ID 12자리. 환경 공급자의 계정 제한과 같은 값을 사용한다. |
| `create_roles` | 기본 `true`. 세 역할 모두 생성하거나 모두 재사용한다. |
| `existing_role_arns` | 기본 `null`. 재사용 시 `cluster`, `node`, `cni`에 각각 같은 대상 계정의 전용 역할 ARN을 입력한다. 경로가 달라도 이름이 동일하면 거절한다. |

- 생성 시 `create_roles = true`로 두고 `existing_role_arns`를 생략한다. 출력 `role_arns`는 정책 연결 완료에 의존하므로 소비하는 EKS 자원도 순서가 보장된다. `managed_role_names`에는 키별 역할 이름이 담긴다.
- 재사용 시 `create_roles = false`와 세 ARN을 함께 제공한다. [모의 입력 예시](tests/roles.tftest.hcl)의 `reuse_existing_roles`를 참고한다. ARN을 `role_arns`로 그대로 전달하고 `managed_role_names`는 빈 맵이다. 역할 조회, 생성, 정책 변경 및 삭제를 수행할 IAM 자원이 없다.
- 이미 생성한 역할의 관리 방식을 전환하면 Terraform이 **기존에 관리하던 역할**의 삭제를 계획할 수 있다. 단순히 플래그를 전환하지 말고 승인된 상태 이관 및 권한 인수 절차를 먼저 정한다.

## Pod Identity와 구축 전 확인

[애드온 인증 권고](https://docs.aws.amazon.com/eks/latest/userguide/add-ons-iam.html)에 따라 Pod Identity를 채택했다. IRSA에 필요한 클러스터별 IAM OIDC 공급자 없이 VPC CNI 애드온에서 직접 연결을 관리한다. 워커의 `eks-auth:AssumeRoleForPodIdentity` 권한과 [Pod Identity Agent](https://docs.aws.amazon.com/eks/latest/userguide/pod-id-agent-setup.html)가 필요하다. 워커에서 ECR 이미지와 EKS Auth API에 접근할 경로도 확인한다.

CNI 역할은 [신뢰 정책](https://docs.aws.amazon.com/eks/latest/userguide/pod-id-role.html)의 `sts:AssumeRole`과 `sts:TagSession`에 [세션 태그](https://docs.aws.amazon.com/eks/latest/userguide/pod-id-abac.html) 조건을 둔다. `aws:RequestTag/eks-cluster-arn`은 해당 리전·계정·클러스터 ARN 전체와 `StringEquals`로 대조한다. 네임스페이스 `kube-system`과 서비스 계정 `aws-node`도 동시에 일치해야 한다. sandbox는 `arn:aws:eks:ap-southeast-2:<ACCOUNT_ID>:cluster/moduta-sandbox`, demo는 `arn:aws:eks:ap-northeast-2:<ACCOUNT_ID>:cluster/moduta-demo`만 허용한다. 세션 태그를 끄지 않는다. 해당 서비스 계정 사용 권한과 Pod Identity 연결 변경 권한도 제한한다.

승인 후 생성 방식에서는 역할 생성·태깅·정책 연결 권한을 확인한다. 두 방식 모두 배포 주체가 각 역할을 서비스에 전달할 [iam:PassRole](https://docs.aws.amazon.com/eks/latest/userguide/pod-id-association.html) 권한과 EKS 작업 권한이 필요하다. 재사용 시 실제 역할의 신뢰 관계와 정책, 권한 경계, 환경별 분리는 계정 담당자가 검증한다. ARN 형식 검증으로 이 항목을 확인할 수 없다.

## Load Balancer Controller 전용 역할

[alb-controller 모듈](../alb-controller/README.md)은 demo에서 명시적으로 선택한 경우에만 별도 역할을 생성하거나 승인된 전용 역할을 재사용한다. 기존 `cluster`·`node`·`cni` 인터페이스와 `aws-node` 연결은 유지한다. 워커에 ALB 관리 권한을 추가하지 않는다.

`pods.eks.amazonaws.com`에 `sts:AssumeRole`과 `sts:TagSession`을 허용할 때 demo 클러스터 ARN과 `kube-system/aws-load-balancer-controller`의 네임스페이스·서비스 계정 태그를 모두 제한한다. 재사용 시에도 실제 신뢰 조건과 정책을 대조한다. 같은 서비스 계정에 IRSA를 함께 설정하지 않는다.

## 이미지 발행과 후속 역할

[GitHub OIDC 발행 모듈](../github-oidc-ecr/)은 demo에서 EKS와 독립적으로 선택한다. 기본값은 `null`이다. 승인한 저장소의 ID와 main subject를 검사하고 전용 역할에 해당 ECR 발행 권한만 부여한다. EKS 관리자·워커·CNI·클러스터 및 Controller 역할과 이름이 겹치지 않게 한다.

AI 모델 읽기는 승인된 S3 경로로, Cluster Autoscaler는 대상 클러스터의 자원으로 한정한다. 두 워크로드에 별도 서비스 계정과 역할을 하나씩 연결할 예정이다. 이 역할들은 아직 생성하지 않는다.

저장소 루트에서 `./scripts/check-terraform.sh`로 실행한다. IAM 테스트는 모의 AWS 공급자의 `command = plan`으로 신뢰 정책, 허용 정책 목록, 환경 분리와 잘못된 재사용 입력을 검사한다.
