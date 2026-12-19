# 모두타 공유 EKS

[환경 설정과 로컬 검사](../../README.md) · [IAM 정책과 신뢰 관계](../iam/) · [아키텍처 v0.34](../../../docs/infra-v3.md)

**구현 완료** — 서울 리전에서 활성화한 환경마다 `moduta-<환경>` 클러스터 하나를 중앙·서울·대전이 공유한다. 제어 영역과 관리형 노드 그룹은 기존 두 AZ의 워크로드 서브넷에만 연결한다. 데이터 서브넷은 중복 검사용이다. 실제 AWS 연결과 배포는 승인 후 검증한다.

## 입력과 출력

| 입력 | 의미 |
| --- | --- |
| `environment`, `aws_account_id` | `sandbox` 또는 `demo`, 공급자에 허용한 12자리 계정 ID |
| `vpc_id`, `workload_subnet_ids`, `data_subnet_ids` | 같은 network 모듈에서 받은 VPC와 각 계층의 서로 다른 서브넷 ID 두 개씩 |
| `role_arns` | IAM 모듈의 `cluster`, `node`, `cni` 역할. 생성 시 정책 연결 후 전달된다. |
| `admin_role_arn`, `operator_security_group_id` | 같은 계정의 설치·복구용 IAM 역할과 관리 호스트 전용 SG. 둘 다 필수다. |
| `kubernetes_version` | 기본 `1.36`. 2027년 1월 기준 `1.35`, `1.36`, `1.37` 허용 |
| `addon_versions` | 선택한 애드온 이름별 `vX.Y.Z-eksbuild.N`. 기본은 빈 맵이다. |
| `node_group_scaling` | 그룹별 `min_size`, `desired_size`, `max_size` 재정의. 시험 중 1~2의 정수이며 최소 ≤ 초기 희망 ≤ 최대 순이다. |

출력은 `cluster_name`, `cluster_endpoint`, `cluster_security_group_id`, `node_groups`(이름·유형·최소/희망/최대·라벨), `addon_versions`다. 환경에서는 `eks`로 묶어서 출력한다. 실행 후 희망 수량은 마지막으로 새로 고친 상태의 값이며 실제 준비된 노드 수는 따로 확인한다.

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
4. **AWS 검증 대기** — 버전 미지정 시 생성 시점의 [호환 기본 빌드](https://docs.aws.amazon.com/eks/latest/userguide/creating-an-add-on.html)를 사용한다. 자동으로 최신 버전을 추적하지 않는다. 승인 후 서울에서 `DescribeAddonVersions`와 `DescribeAddonConfiguration`으로 네 애드온의 호환 버전·플랫폼·아키텍처·권한을 확인하고 재현성이 필요하면 `addon_versions`로 고정한다. CNI는 [Pod Identity 최소 빌드](https://docs.aws.amazon.com/eks/latest/userguide/retreive-iam-info.html) `v1.15.5-eksbuild.1` 이상, kube-proxy는 클러스터와 같은 마이너를 요구한다. 실제 Pod IP 할당, 서비스 통신과 DNS 조회를 시험한다.

## 관리자 접근과 장애 복구

- [Private Endpoint](https://docs.aws.amazon.com/eks/latest/userguide/cluster-endpoint.html)만 켠다. VPC의 기본 SG는 계속 수신·송신 허용 규칙이 없다. [EKS가 생성하는 별도 SG](https://docs.aws.amazon.com/eks/latest/userguide/sec-group-reqs.html)를 워커에 명시적으로 연결한다. 이 SG는 자체 통신과 기본 외부 송신을 허용한다. 송신을 제한할 때는 TCP 443·10250, DNS TCP/UDP 53, 노드 간 통신과 이미지·AWS API 경로를 먼저 검증한다.
- 제어 영역 ENI에만 추가한 전용 SG가 승인된 관리 호스트 SG에서 오는 TCP 443을 허용한다. **관리 호스트와 사설 접속 경로는 팀 협의 사항**이다. 기존 VPC 내 관리 환경 등 SG 참조가 가능한 경로, 사설 DNS 해석, 라우팅, 호스트 송신 규칙을 확인한다. 호스트나 VPN을 생성하지 않는다. 관리 호스트는 워커가 0대여도 접근 가능해야 한다.
- `API` 인증을 사용한다. 생성자 자동 관리 권한을 끄고 [STANDARD Access Entry](https://docs.aws.amazon.com/eks/latest/userguide/creating-access-entries.html) 한 개에만 [AmazonEKSClusterAdminPolicy](https://docs.aws.amazon.com/eks/latest/userguide/access-policies.html)를 클러스터 범위로 연결한다. CRD 설치·복구가 가능한 강한 권한이므로 승인된 운영자만 단기 세션으로 사용한다. 일반 배포에는 별도의 제한된 권한을 설계한다. 관리형 노드 역할의 Access Entry는 EKS가 관리한다.
- 승인 후 관리 호스트에서 운영 역할을 인수하고 `eks:DescribeCluster`로 kubeconfig를 구성한다. `kubectl` 인증·권한과 노드 상태를 확인한 뒤 Argo CD를 초기 설치한다. 복구 시 먼저 DNS와 443 경로를 확인하고 인증을 잃었다면 독립된 AWS 운영 권한으로 Access Entry와 정책 연결을 복구한다. 같은 이름으로 역할을 다시 만들면 Access Entry도 재생성해야 한다. 공개 API로 전환하지 않는다.

## 자동 확장과 일일 운영 설계

[관리형 노드 그룹](https://docs.aws.amazon.com/eks/latest/userguide/managed-node-groups.html)의 ASG에 EKS가 추가하는 검색 태그 `k8s.io/cluster-autoscaler/enabled`와 `k8s.io/cluster-autoscaler/<클러스터 이름>`을 확인한다. Terraform은 ASG에 `k8s.io/cluster-autoscaler/node-template/label/moduta.io/role`을 추가한다. [Cluster Autoscaler](https://docs.aws.amazon.com/eks/latest/best-practices/cas.html)는 클러스터와 같은 마이너 버전으로 설치하고 ASG 변경 권한을 두 검색 태그로 제한할 예정이다. HPA는 지표에 따라 Pod 수를 조정하고 Autoscaler는 배치 대기 Pod와 자원 요청량에 따라 워커 수를 조정한다. 지표 공급자·HPA·Autoscaler 설치와 IAM은 후속 작업이다.

- Terraform은 최소·최대를 계속 관리한다. 최초 생성 이후 `scaling_config[0].desired_size`만 변경 감지에서 제외한다. 상한을 낮출 때는 실제 희망 수량을 먼저 범위 안으로 맞춘다.
- [시험일별 종료와 복원](../../../README.md#시험일별-종료와-복원)은 운영안이다. 동기화와 자동 확장을 멈추고 작업과 중단 예산을 확인해 안전하게 비운 후, 클러스터 밖에서 그룹별 최소·희망을 0으로 내린다. 플랫폼은 마지막에 내린다. 정지 중에는 Terraform 변경을 보류한다. `eks = null`로 바꾸면 삭제 계획이 생길 수 있다.
- 다음 날 플랫폼부터 최소·희망 1, 최대 2로 복원한다. Ready 확인 후 나머지를 복원하고 시스템 Pod와 워커 5대를 확인한 다음 자동 조정을 재개한다. 워커 0대에서도 제어 영역과 NAT 등은 과금될 수 있다. [노드 업데이트](https://docs.aws.amazon.com/eks/latest/userguide/managed-node-update-behavior.html)는 일시적으로 ASG 상한과 희망 수를 늘릴 수 있어 시험과 분리해 비용·할당량을 확인한다.

저장소 루트에서 `./scripts/check-terraform.sh`를 실행하면 [모의 계획 테스트](tests/cluster.tftest.hcl)를 포함해 검사한다. 계정 권한, 연결성, 실제 자동 확장과 일일 복원은 이 검사 범위 밖이다.
