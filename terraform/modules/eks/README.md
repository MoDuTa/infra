# 모두타 공유 EKS

[환경 설정과 로컬 검사](../../README.md) · [IAM 정책과 신뢰 관계](../iam/) · [아키텍처 v0.34](../../../docs/infra-v3.md)

**구현 완료** — 활성화한 환경마다 `moduta-<환경>` 클러스터 하나를 중앙·서울·대전이 공유한다. 제어 영역과 관리형 노드 그룹은 기존 두 AZ의 워크로드 서브넷에만 연결한다. 데이터 서브넷은 중복 검사용이다. 실제 AWS 연결과 배포는 승인 후 검증한다.

환경 루트의 AWS 공급자를 상속한다. 실제 구축 대상인 demo는 서울(`ap-northeast-2`)이다. sandbox는 시드니(`ap-southeast-2`)에서 지원 범위와 사설 통신 경로를 별도 확인한 뒤에만 검토한다. 양쪽 모두 기본값은 `eks = null`이다. `seoul`·`daejeon`은 서비스 배치 라벨이다.

## 입력과 출력

| 입력 | 의미 |
| --- | --- |
| `environment`, `aws_account_id` | `sandbox` 또는 `demo`, 공급자에 허용한 12자리 계정 ID |
| `vpc_id`, `workload_subnet_ids`, `data_subnet_ids` | 같은 network 모듈에서 받은 VPC와 각 계층의 서로 다른 서브넷 ID 두 개씩 |
| `vpc_cidr`, `service_ipv4_cidr` | 환경의 VPC CIDR과 선택할 Service CIDR. 후자를 지정한 경우 전자도 필수다. |
| `role_arns` | IAM 모듈의 `cluster`, `node`, `cni` 역할. 생성 시 정책 연결 후 전달된다. |
| `admin_role_arn`, `operator_security_group_id` | 같은 계정의 설치·복구용 IAM 역할과 관리 호스트 전용 SG. 둘 다 필수다. |
| `kubernetes_version` | 기본 `1.36`. 2027년 1월 기준 `1.35`, `1.36`, `1.37` 허용 |
| `addon_versions` | 선택한 애드온 이름별 `vX.Y.Z-eksbuild.N`. 기본은 빈 맵이다. |
| `node_group_scaling` | 그룹별 `min_size`, `desired_size`, `max_size` 재정의. 시험 중 1~2의 정수이며 최소 ≤ 초기 희망 ≤ 최대 순이다. |

출력은 `cluster_name`, `cluster_endpoint`, `cluster_security_group_id`, `node_groups`(이름·유형·최소/희망/최대·라벨), `addon_versions`다. 환경에서는 `eks`로 묶어서 출력한다. 실행 후 희망 수량은 마지막으로 새로 고친 상태의 값이며 실제 준비된 노드 수는 따로 확인한다.

## 최초 생성 전 Service CIDR 확인

`eks.service_ipv4_cidr`를 생략하면 EKS가 `10.100.0.0/16` 또는 `172.20.0.0/16`을 선택한다. 두 후보를 VPC의 모든 CIDR·서브넷, 관리망, VPN, VPC Peering과 향후 연결할 네트워크 목록에 대조한다. 충돌 가능성이 있으면 환경별로 별도 대역을 승인받아 **처음 생성할 때** 지정한다. [EKS API](https://docs.aws.amazon.com/eks/latest/APIReference/API_KubernetesNetworkConfigRequest.html)는 생성 이후 변경을 허용하지 않는다. 값을 바꾸는 계획에 클러스터 교체가 포함되면 중지하고 이전·복구 방안을 검토한다.

명시한 대역은 RFC 1918 범위 안의 정렬된 IPv4 /12~24여야 한다. 모듈은 환경에서 전달한 단일 `vpc_cidr`과의 동일·포함 관계를 양방향으로 검사한다. 인접 대역은 허용한다. 기본 후보, 추가 VPC CIDR 또는 [외부 연결망과의 충돌](https://docs.aws.amazon.com/eks/latest/userguide/network-reqs.html)은 자동으로 검사하지 않는다.

## 워커와 워크로드 배치

| `moduta.io/role` 라벨 값 | On-Demand 유형 | 최소 / 초기 / 최대 | 배치할 업무 |
| --- | --- | --- | --- |
| `central` | t3.large | 1 / 1 / 2 | Spring Cloud Gateway, 관리자 웹, Account, Tenant, 중앙 Rental·Billing·Payment |
| `seoul` | t3.large | 1 / 1 / 2 | 서울 지자체 백엔드 |
| `daejeon` | t3.large | 1 / 1 / 2 | 대전 지자체 백엔드 |
| `ai` | t3.medium | 1 / 1 / 2 | 서울·대전 수요 예측, 공용 마일리지 추천 |
| `platform` | t3.large | 1 / 1 / 2 | Argo CD, Prometheus, Grafana, AWS Load Balancer Controller, Cluster Autoscaler |

- 워커는 통합 5대, 부하 최대 10대다. 별도 Kafka EC2 한 대를 포함한 전체는 6대와 11대다. Kafka와 위 업무 소프트웨어는 이 모듈이 설치하지 않는다.
- [시작 템플릿](https://docs.aws.amazon.com/eks/latest/userguide/launch-templates.html)에 인스턴스 유형과 AL2023 x86_64용 암호화 gp3 루트 디스크 30GiB, 종료 시 삭제를 지정한다. 노드 그룹에는 유형과 디스크를 중복 지정하지 않는다. 인스턴스·볼륨·그룹에 `Environment`와 `NodeRole` 등을 태깅한다. SSH 키를 생략하고 공인 IP 할당을 끈다.
- [AWS 공급자 6.25.0](https://github.com/hashicorp/terraform-provider-aws/blob/v6.25.0/internal/service/ec2/ec2_launch_template.go#L1247-L1259)은 시작 템플릿의 인스턴스 유형을 조회한 뒤 크레딧 설정을 전달한다. 배포 주체에게 `ec2:DescribeInstanceTypes` 권한이 필요하다.
- IMDSv2 토큰과 응답 홉 제한 1을 사용한다. 일반 Pod는 Pod Identity를 사용하고 `hostNetwork` Pod의 IMDS 접근은 별도로 통제한다. 향후 컨트롤러가 IMDS로 리전·VPC를 찾지 못하면 설정으로 전달한다. [T3 Standard](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/burstable-performance-instances-standard-mode.html)로 잉여 CPU 크레딧 과금을 피한다. 크레딧 소진 시 성능이 제한될 수 있어 시험 중 잔량을 함께 기록한다.
- **배치 설계** — Kustomize의 `overlays/seoul`은 `nodeSelector: {moduta.io/role: seoul}`, 대전은 `daejeon`을 사용한다. 네임스페이스와 이미지 태그, Argo CD Application을 분리해 한 지역만 복원한다. 라벨은 배치 조건이므로 별도 RBAC와 네트워크 정책도 필요하다. 새 지자체는 비용 승인 후 `local.instance_types`에 한 행을 추가하고 구성 검증과 overlay를 갱신한다.
- 현재 taint는 없다. 전용 노드를 강제할 때는 해당 서비스의 toleration과 CNI·Agent·kube-proxy·CoreDNS 배치를 먼저 검증한다. 두 AZ에 연결되어도 그룹당 한 대면 이중화되지 않는다. Gateway 장애 시험은 서로 다른 AZ에서 중앙 워커와 Gateway Pod가 각각 Ready일 때만 실시한다.

## 제어 영역과 애드온

[AWS 지원 일정](https://docs.aws.amazon.com/eks/latest/userguide/kubernetes-versions.html)에서 1.36은 2027년 8월 2일까지 표준 지원 대상이다. 1월 시험에 여유를 두고 기본값으로 선택했다. `STANDARD`로 [유료 연장 지원을 끄면](https://docs.aws.amazon.com/eks/latest/userguide/disable-extended-support.html) 지원 종료 시 자동 업그레이드 대상이 되므로 그 전에 업그레이드를 검토한다.

`bootstrap_self_managed_addons = false`로 자체 관리 기본 설치를 끄고 네 개 모두 EKS 관리형으로 구성한다. 기존 설치를 강제로 덮어쓰지 않는다.

1. 운영자 접속 규칙과 IAM 정책을 준비하고 클러스터를 생성한다.
2. [Pod Identity Agent](https://docs.aws.amazon.com/eks/latest/userguide/pod-id-agent-setup.html)를 먼저 등록한다. [VPC CNI](https://docs.aws.amazon.com/eks/latest/userguide/managing-vpc-cni.html) 애드온 자체가 `kube-system/aws-node`와 전용 역할의 연결을 소유한다. 워커의 EKS Auth 접근, Agent의 링크 로컬 주소, 세션 태그를 확인한다.
3. CNI와 [kube-proxy](https://docs.aws.amazon.com/eks/latest/userguide/managing-kube-proxy.html) DaemonSet 등록 및 관리자 정책 연결 후 워커를 생성한다. [CoreDNS](https://docs.aws.amazon.com/eks/latest/userguide/managing-coredns.html)는 워커가 준비된 다음 설치한다.
4. **최초 생성 검증 대기** — 워커 0대에서 Agent가 `ACTIVE`가 되는지는 확인되지 않았다. kube-proxy는 Agent와 병렬로 등록할 수 있다. [구축 체크리스트](../../../docs/infra-implementation-checklist.md#eks-구축과-변경-전)에 따라 Agent가 워커를 기다리는지 점검한다.

### 신규 설치와 업그레이드

신규 설치에서 버전을 생략하면 생성 시점의 [호환 기본 빌드](https://docs.aws.amazon.com/eks/latest/userguide/creating-an-add-on.html)를 사용한다. 자동으로 최신 버전을 추적하지 않는다. 승인 후 demo는 서울, sandbox는 시드니에서 각각 `DescribeAddonVersions`와 `DescribeAddonConfiguration`으로 네 애드온의 호환 버전·플랫폼·아키텍처·권한을 확인하고 재현성이 필요하면 `addon_versions`로 고정한다. CNI는 [Pod Identity 최소 빌드](https://docs.aws.amazon.com/eks/latest/userguide/retreive-iam-info.html) `v1.15.5-eksbuild.1` 이상, kube-proxy는 클러스터와 같은 마이너를 요구한다. 실제 Pod IP 할당, 서비스 통신과 DNS 조회를 시험한다.

기존 클러스터의 [애드온은 제어 영역과 함께 자동으로 업데이트되지 않는다](https://docs.aws.amazon.com/eks/latest/userguide/updating-an-add-on.html). 입력만으로 신규 생성과 업그레이드를 구별할 수 없으므로 변경 담당자가 다음을 확인한다.

1. 현재 제어 영역·노드·네 애드온의 버전, 설정과 상태를 기록한다. 목표 Kubernetes 마이너를 정하고 한 단계씩 진행한다. 해당 리전의 `DescribeAddonVersions`에서 목표 버전과 플랫폼, 아키텍처에 맞는 kube-proxy, CoreDNS, VPC CNI, Pod Identity Agent 빌드를 확인한다. 먼저 필요한 호환 업데이트는 별도 단계로 적용한다.
2. 변경 전에 `eks.kubernetes_version`과 **같은 마이너**의 실제 호환 빌드를 `eks.addon_versions["kube-proxy"]`에 명시한다. 다른 애드온도 호환되는 버전과 설정을 준비한다. 제어 영역 업데이트 후 각 애드온·노드 업데이트 결과를 확인한다. 생략하면 기존 버전이 남을 수 있다.
3. `DescribeCluster`와 `DescribeAddon`의 실제 마이너를 대조하고 kube-proxy DaemonSet의 이미지와 준비 수를 확인한다. 네 애드온의 `ACTIVE`와 상태 이상 유무, 노드 Ready, Pod IP 할당, 시험 Pod에서 서비스 DNS 조회와 ClusterIP 경유 통신을 검증한다.
4. 실패하면 후속 배포를 멈추고 업데이트 오류, `health.issues`, Pod 이벤트와 설정 충돌을 조사한다. 현재 제어 영역과 호환되는 경우에만 이전 애드온 빌드·설정을 복원한다. 호환되지 않으면 지원 빌드로 수정하고 Terraform 입력을 동기화한 뒤 같은 검증을 반복한다. 제어 영역 다운그레이드를 복구 수단으로 가정하지 않는다.

## 관리자 접근과 장애 복구

- [Private Endpoint](https://docs.aws.amazon.com/eks/latest/userguide/cluster-endpoint.html)만 켠다. VPC의 기본 SG는 계속 수신·송신 허용 규칙이 없다. [EKS가 생성하는 별도 SG](https://docs.aws.amazon.com/eks/latest/userguide/sec-group-reqs.html)를 워커에 명시적으로 연결한다. 이 SG는 자체 통신과 기본 외부 송신을 허용한다. 송신을 제한할 때는 TCP 443·10250, DNS TCP/UDP 53, 노드 간 통신과 이미지·AWS API 경로를 먼저 검증한다.
- 제어 영역 ENI에만 추가한 전용 SG가 승인된 관리 호스트 SG에서 오는 TCP 443을 허용한다. **관리 호스트와 사설 접속 경로는 팀 협의 사항**이다. 기존 VPC 내 관리 환경 등 SG 참조가 가능한 경로, 사설 DNS 해석, 라우팅, 호스트 송신 규칙을 확인한다. 호스트나 VPN을 생성하지 않는다. 관리 호스트는 워커가 0대여도 접근 가능해야 한다.
- `API` 인증을 사용한다. 생성자 자동 관리 권한을 끄고 [STANDARD Access Entry](https://docs.aws.amazon.com/eks/latest/userguide/creating-access-entries.html) 한 개에만 [AmazonEKSClusterAdminPolicy](https://docs.aws.amazon.com/eks/latest/userguide/access-policies.html)를 클러스터 범위로 연결한다. CRD 설치·복구가 가능한 강한 권한이므로 승인된 운영자만 단기 세션으로 사용한다. 일반 배포에는 별도의 제한된 권한을 설계한다. 관리형 노드 역할의 Access Entry는 EKS가 관리한다.
- 승인 후 관리 호스트에서 운영 역할을 인수하고 `eks:DescribeCluster`로 kubeconfig를 구성한다. `kubectl` 인증·권한과 노드 상태를 확인한 뒤 Argo CD를 초기 설치한다. 복구 시 먼저 DNS와 443 경로를 확인하고 인증을 잃었다면 독립된 AWS 운영 권한으로 Access Entry와 정책 연결을 복구한다. 같은 이름으로 역할을 다시 만들면 Access Entry도 재생성해야 한다. 공개 API로 전환하지 않는다.

### 운영 역할 교체와 동일 ARN 복구

일반 교체는 `eks.admin_role_arn`을 새 역할 ARN으로 변경한다. 같은 이름으로 역할을 재생성하면 ARN이 같아도 EKS가 저장한 내부 역할 ID가 달라진다. 이때는 입력 변경만으로 교체가 감지되지 않는다. **두 경우 모두 대체 접근을 검증하기 전에는 기존 권한을 제거하지 않는다.** 아래는 승인된 작업 창의 절차다.

[선생성 설정은 의존 리소스에 전파](https://developer.hashicorp.com/terraform/language/meta-arguments/lifecycle)되므로 정책 연결과 엔트리 양쪽에서 제외했다. 동일 주체를 중복 등록할 수 없고 [엔트리를 삭제하면 정책 연결도 제거](https://docs.aws.amazon.com/eks/latest/userguide/deleting-access-entries.html)된다. 따라서 연결은 엔트리의 고유 `access_entry_arn`이 바뀔 때 함께 교체한다.

1. 승인된 별도 임시 역할과 만료·회수 담당자를 정한다. 현재 역할이 이미 동작하지 않으면 독립적으로 EKS 관리 API를 사용할 주체를 확보한다. 확보 전에는 중단한다.
2. 기존 Terraform 주소와 분리해 대체 역할의 STANDARD Access Entry와 복구에 필요한 범위의 정책을 연결한다. 임시 리소스의 소유자와 정리 대상을 기록한다.
3. 권한 전파 후 관리 호스트에서 대체 역할의 새 세션과 별도 kubeconfig로 사설 API에 접속한다. `kubectl get nodes`와 실제 필요한 작업별 `kubectl auth can-i`로 검증한다. 검증에 실패하면 기존 접근을 유지하고 중단한다.
4. 동시 변경을 막고 해당 환경의 상태 잠금·복원 지점, AWS 엔트리와 정책 목록, Terraform 상태를 대조한다. 동일 ARN 복구는 `module.eks[0].aws_eks_access_entry.operator`의 명시적 교체(`-replace`)를 검토한다. 계획에서 정책 연결 해제가 엔트리 삭제보다 앞서는지 확인한다. 재연결이 누락되면 `module.eks[0].aws_eks_access_policy_association.operator`도 교체 대상으로 명시해 재검토한다. 선생성이나 다른 리소스 교체가 남아 있으면 중단한다.
5. 승인된 Terraform 변경으로 기존 정책 연결을 해제한 뒤 기존 엔트리를 제거한다. 대체 역할은 계속 유지한다.
6. 새 역할 또는 재생성된 역할에 엔트리를 만든 뒤 관리자 정책 연결이 복원되는지 확인한다. 같은 주체를 수동으로 중복 생성하지 않는다.
7. 새 세션에서 복구한 운영 역할로 3단계의 접근·권한 검증을 반복하고 AWS 목록과 Terraform 상태 및 후속 변경 계획이 일치하는지 확인한다.
8. 검증 성공 후에만 임시 정책 연결, 엔트리, 불필요한 역할·권한을 정리한다. 일반 교체라면 이전 역할의 권한 회수도 확인한다.
9. 실패하면 대체 접근을 유지한다. DNS·보안 그룹, 역할 ID와 신뢰 관계, 정책 범위, 전파 지연을 확인한다. 유효한 이전 역할로 되돌리거나 재생성한 역할에 누락된 연결을 복원한다. 긴급 수동 복구 후에는 실제 목록을 다시 조회해 상태를 새로 고치고, 상태 밖에 있는 관리 대상은 해당 주소로 가져온 뒤 차이를 재검토한다. 상태 파일 직접 편집·임의 삭제나 오래된 계획 재사용을 피하고 7단계부터 재검증한다.

## 자동 확장과 일일 운영 설계

[관리형 노드 그룹](https://docs.aws.amazon.com/eks/latest/userguide/managed-node-groups.html)의 ASG에 EKS가 추가하는 검색 태그 `k8s.io/cluster-autoscaler/enabled`와 `k8s.io/cluster-autoscaler/<클러스터 이름>`을 확인한다. Terraform은 ASG에 `k8s.io/cluster-autoscaler/node-template/label/moduta.io/role`을 추가한다. [Cluster Autoscaler](https://docs.aws.amazon.com/eks/latest/best-practices/cas.html)는 클러스터와 같은 마이너 버전으로 설치하고 ASG 변경 권한을 두 검색 태그로 제한할 예정이다. HPA는 지표에 따라 Pod 수를 조정하고 Autoscaler는 배치 대기 Pod와 자원 요청량에 따라 워커 수를 조정한다. 지표 공급자·HPA·Autoscaler 설치와 IAM은 후속 작업이다.

### 기존 그룹의 최소·최대 변경

최초 생성 때는 입력한 `desired_size`(기본 1)를 적용한다. 이후 Terraform은 최소·최대만 관리하고 `scaling_config[0].desired_size`는 무시한다. 입력만 바꿔도 실제 희망 수량이 바뀌지는 않는다. [공급자 6.25.0](https://github.com/hashicorp/terraform-provider-aws/blob/v6.25.0/internal/service/eks/node_group.go)은 범위 변경 시 희망 수량도 전송한다.

1. [Autoscaler](https://docs.aws.amazon.com/eks/latest/APIReference/API_NodegroupScalingConfig.html)와 다른 수동 조정을 일시 중지한다. EKS와 ASG의 실제 최소·희망·최대, Ready 노드 수, 기존 설정을 기록한다. 기존 범위와 목표 범위가 겹치지 않으면 먼저 범위를 넓힌다.
2. 최소를 올리기 전에 실제 희망을 새 최소 이상으로 올린다. 예를 들어 `1/1/2 → 2/2/2`는 승인된 운영자가 먼저 `1/2/2`로 조정하고 두 워커가 Ready인지 확인한 뒤 Terraform에서 최소를 2로 변경한다. 입력도 `2/2/2`로 맞춘다.
3. 최대를 낮추기 전에는 중단 예산과 대체 용량을 확인하고 워크로드를 안전하게 비운 뒤 실제 희망을 새 최대 이하로 내린다. 기존·목표 범위 안에서 수량이 안정되면 최신 상태로 변경 계획을 다시 확인한다.
4. 변경 후 최소 ≤ 실제 희망 ≤ 최대, 업데이트 성공, 노드·Pod 상태를 대조한 뒤 자동 조정을 재개한다. 실패하면 자동 조정을 계속 중지하고 실제 수량과 이벤트를 확인한다. 필요한 경우 범위를 먼저 넓혀 기록한 희망 수량과 이전 최소·최대를 복원하고 코드와 실제 상태를 다시 대조한다.

### 일일 정지와 복원

- [시험일별 종료와 복원](../../../README.md#시험일별-종료와-복원)은 운영안이다. 동기화와 자동 확장을 멈추고 작업과 중단 예산을 확인해 안전하게 비운 후, 클러스터 밖에서 그룹별 최소·희망을 0으로 내린다. 플랫폼은 마지막에 내린다. 정지 중에는 Terraform 변경을 보류한다. `eks = null`로 바꾸면 삭제 계획이 생길 수 있다.
- 다음 날 플랫폼부터 최소·희망 1, 최대 2로 복원한다. Ready 확인 후 나머지를 복원하고 시스템 Pod와 워커 5대를 확인한 다음 자동 조정을 재개한다. 워커 0대에서도 제어 영역과 NAT 등은 과금될 수 있다. [노드 업데이트](https://docs.aws.amazon.com/eks/latest/userguide/managed-node-update-behavior.html)는 일시적으로 ASG 상한과 희망 수를 늘릴 수 있어 시험과 분리해 비용·할당량을 확인한다.

저장소 루트에서 `./scripts/check-terraform.sh`를 실행하면 [모의 계획 테스트](tests/cluster.tftest.hcl)를 포함해 검사한다. 계정 권한, 연결성, 실제 자동 확장과 일일 복원은 이 검사 범위 밖이다.
