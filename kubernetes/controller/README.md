# demo AWS Load Balancer Controller

[Terraform 역할과 SG](../../terraform/modules/alb-controller/README.md) · [두 Ingress와 Service 계약](../ingress/README.md) · [공식 매니페스트 설치 절차](https://docs.aws.amazon.com/eks/latest/userguide/lbc-manifest.html)

서울 demo의 기존 공유 EKS에서만 사용한다. 기본 입력은 비활성이다. sandbox는 로컬 정적 검사와 모의 시험 전용이며 개인 AWS 프리티어 계정을 연결하지 않는다. 실제 설치, 인증서 발급, AWS 리소스 생성과 통신 확인은 교육기관의 AWS 사용 승인 후 진행한다.

## 버전과 소유권

[Controller v3.8.0](https://github.com/kubernetes-sigs/aws-load-balancer-controller/releases/tag/v3.8.0)과 [공식 지원 범위](https://github.com/kubernetes-sigs/aws-load-balancer-controller/blob/v3.8.0/docs/deploy/installation.md)를 검토해 EKS 기본값 1.36을 로컬 검증 기준으로 삼았다. 이미지 태그와 RBAC·CRD를 함께 고정했다. [공식 배포 파일](upstream/)은 [Apache 2.0](upstream/LICENSE)으로 제공되며 원문을 보존했다. 원본만 따로 배포하지 않는다.

| 릴리스 파일 | SHA-256 |
| --- | --- |
| [v3_8_0_full.yaml](https://github.com/kubernetes-sigs/aws-load-balancer-controller/releases/download/v3.8.0/v3_8_0_full.yaml) | `199303facf4bb801414159e11e862dcf22c5084505fa839fe4c106ce59e1fb41` |
| [v3_8_0_ingclass.yaml](https://github.com/kubernetes-sigs/aws-load-balancer-controller/releases/download/v3.8.0/v3_8_0_ingclass.yaml) | `90b9750cbab4c65372180c1d5efa46024c1a2f6f0d857eaf6755e512a0078384` |

- **Terraform**은 계정·클러스터·네임스페이스·ServiceAccount를 제한한 Pod Identity와 전용 SG를 관리한다. Controller에 SG 변경 권한이 없다. `kube-system/aws-load-balancer-controller`에 IRSA 주석을 추가하지 않는다. `aws-node`는 기존 CNI 역할을 사용한다.
- **Kustomize**는 [배포 설정](deployment.yaml), [권한](rbac.yaml), [웹훅](webhooks.yaml)을 공식 파일에 반영한다. [구성](kustomization.yaml)은 IngressClassParams와 TargetGroupBinding CRD만 포함한다. IngressClass `alb`는 `central` namespace, 내부 스킴, IP 대상을 사용한다. 이 클래스와 해당 namespace에서 Ingress 및 Service를 변경할 권한을 신뢰하는 배포 주체에 한정한다.
- **Controller**는 두 Ingress로 ALB 한 개, HTTP 80 리스너, 규칙 및 대상 그룹을 관리한다. Service 자동 변환 웹훅, Service/NLB와 Gateway API Controller, 용량 예약, WAF·Shield, 백엔드 SG 관리 기능을 끈다. Global Accelerator·QUIC·대상 제어 사이드카·멀티클러스터 대상 그룹을 사용하지 않는다. [리더 선출](https://github.com/kubernetes-sigs/aws-load-balancer-controller/blob/v3.8.0/pkg/config/runtime_config.go#L161)은 Lease만 사용하므로 ConfigMap 변경 권한을 제외했다. 새 기능을 사용하려면 [버전별 플래그](https://github.com/kubernetes-sigs/aws-load-balancer-controller/blob/v3.8.0/docs/deploy/configurations.md), CRD, 웹훅, RBAC와 IAM을 함께 재검토한다.

## 클러스터 없이 검사

[인프라 CI](../../docs/infra-v3.md#인프라-ci)의 `Kubernetes / ALB Validation`도 아래 순서로 검사한다. Linux AMD64용 kubectl의 SHA-256과 내장 Kustomize 버전을 확인하고, 러너 임시 디렉터리에 Python 가상환경과 `ALB_SCHEMA_DIR`을 준비한다. `KUBECONFIG=/dev/null`로 실행하며 클러스터에 배포하지 않는다.

저장소 루트에서 Python 3.11과 kubectl 1.36.1의 내장 Kustomize 5.8.1을 사용했다. 첫 준비 때만 공개 패키지와 스키마를 내려받는다. 이후 같은 디렉터리에서 네트워크 없이 반복 검사할 수 있다. 가상환경과 스키마는 저장소 밖에 둔다.

```sh
ALB_TOOLS="$(mktemp -d)"
python3 -m venv "$ALB_TOOLS/venv"
. "$ALB_TOOLS/venv/bin/activate"
python3 -m pip install -r scripts/requirements-alb.txt
export ALB_SCHEMA_DIR="$ALB_TOOLS/schemas"
python3 scripts/alb_schema.py --fetch
./scripts/check-alb.sh
```

[스키마 검증기](../../scripts/alb_schema.py)는 Kubernetes v1.36.1 OpenAPI와 cert-manager v1.22.0 CRD의 SHA-256을 대조한다. [회귀 검사](../../scripts/test_alb_controller.py)는 합성 입력으로 실제 Kustomize 출력을 파싱해 Controller 구성 15개, Ingress 2개와 배포에서 제외한 로컬 Service 2개를 검사한다. `IntOrString` 포트는 숫자와 포트 이름을 구분한다. 실제 API 서버 기본값, CEL 규칙, admission, 인증서 발급과 AWS 호출은 로컬 스키마 검증의 범위 밖이다.

## 승인 후 설치와 검증 순서

1. 교육기관 계정과 서울 리전, 사설 API 접속 경로, 표준 지원 버전과 기존 설치를 확인한다. 이미 동일 Controller·IngressClass·CRD·웹훅이 있거나 다른 배포 주체가 관리하면 중복 설치를 중단한다. [v3.8.0의 QUIC 감시 코드](https://github.com/kubernetes-sigs/aws-load-balancer-controller/blob/v3.8.0/controllers/quiccid/secretproviderclass_controller.go#L342-L363)는 Secrets Store CSI의 `SecretProviderClass` CRD가 있으면 감시를 등록할 수 있다. 이 CRD가 있거나 추후 추가될 경우 설치를 보류하고 감시에 필요한 읽기 권한(`get`, `list`, `watch`)과 호환성을 검토한다.
2. demo EKS와 Pod Identity Agent, CNI와 DNS, 플랫폼 및 중앙 워커를 준비한다. 전용 역할·정책·연결과 SG를 확인한다. 중앙 워커 시작 템플릿에 대상 SG가 추가되므로 노드 순차 교체와 여유 용량을 검토한다. 플랫폼에서 AWS API와 공개 ECR 이미지에 접근할 수 있는지 확인한다. 리전·VPC·클러스터를 명시해 IMDS를 사용하지 않으며 기존 워커의 IMDSv2 제한을 유지한다.
3. [cert-manager 호환 범위](https://cert-manager.io/docs/releases/)를 대조하고 승인된 v1.22.0의 CRD, Controller, Webhook 및 cainjector 준비를 확인한다. 이 저장소는 cert-manager 설치 자체를 관리하지 않는다. 시험 대상 Kubernetes 버전이 달라지면 해당 버전으로 다시 검증한다.
4. [demo 출력](../../terraform/environments/demo/outputs.tf)의 `alb_controller` 객체만 JSON으로 저장소 밖에 준비한다. 실제 계정의 `role_arn`, `cluster_name`, `region`, `vpc_id`, 입력 순서의 `workload_subnet_ids` 두 개, ALB 전용 `security_group_id`를 독립 대조한다. 대상 SG와 ALB 전용 SG를 혼동하지 않는다. `ALB_CONFIG`로 파일 경로를 전달한다. 원본 또는 단순 Kustomize 결과에는 자리표시자가 남는다.

   ```sh
   python3 scripts/render_alb.py --component controller --config "$ALB_CONFIG"
   ```

   [렌더러](../../scripts/render_alb.py)는 JSON 형식과 필수 필드, ID 형식, 서로 다른 서브넷, 환경, 원본 해시를 검사한다. 역할 ARN은 신원 대조용이며 Pod에 삽입하지 않는다. 실제 소유권·서브넷의 AZ·태그와 SG 규칙은 실환경에서 확인해야 한다. 입력 오류 시 출력 없이 실패한다.
5. 승인된 렌더링 결과를 검토하고 **단계별로** 설치한다. 먼저 두 CRD의 Established 조건을 확인한다. ServiceAccount, Role·ClusterRole과 바인딩, Service, Issuer·Certificate를 준비한다. 인증서 Ready와 TLS Secret 생성 후 Deployment를 기동한다. 두 Pod가 준비되면 웹훅을 등록하고 CA 주입을 확인한 뒤 IngressClassParams와 IngressClass를 설치한다. API 서버가 기존 EKS 관리 SG의 자체 통신으로 Service 443에서 플랫폼 Pod 9443까지 도달하는지 확인한다. 인증서 SAN, 유효 기간과 갱신, Secret 마운트, 웹훅 CA 일치를 확인하고 실패 시 Ingress 생성을 중단한다.
6. `moduta.io/role=platform`에 Controller 2개를 두고 호스트 분산을 선호한다. 플랫폼 워커 1대에서도 배치할 수 있지만 워커 장애는 공유한다. Pod당 요청 100m·200Mi, 상한 200m·500Mi다. 순차 교체 중 최대 3개가 들어갈 여유를 확인한다. TCP 61779의 `/readyz`, `/healthz`, 리더 선출과 Pod Identity를 확인한 뒤 [두 Service와 Ingress 기동 절차](../ingress/README.md#승인-후-기동과-복구)를 따른다.

## 장애와 제거

`IngressClassParams.namespaceSelector`는 Controller가 처리할 범위를 정한다. API 서버는 별도로 `vingress.elbv2.k8s.aws`의 `namespaceSelector`를 보고 `kubernetes.io/metadata.name=central`인 네임스페이스의 모든 Ingress 생성·수정 요청에 이 웹훅을 호출한다. 다른 네임스페이스로 확장할 때는 두 선택자와 배포 권한을 함께 검토한다.

플랫폼 워커 한 대가 멈춰 두 복제본이 모두 중단되거나 TLS 검증이 실패하면 `failurePolicy: Fail`에 따라 `central`의 Ingress 생성·수정이 거부된다. 기존 ALB는 정상 대상에 계속 전달할 수 있으므로 실제 트래픽과 신규 Pod 등록을 따로 점검한다.

웹훅 오류 시 신규 변경을 중단하고 기존 ALB와 대상 그룹 상태를 기록한다. 워커와 Controller Pod의 준비 상태, 이벤트, EndpointSlice, DNS·SG를 확인한다. 원인에 따라 워커를 복구하거나 인증서 갱신·Secret 마운트·CA 재주입을 확인한 뒤 마지막 정상 설정을 복원한다. 웹훅을 우회하거나 두 번째 ALB를 만들지 않는다.

**승인 후 격리 시험** — 격리된 demo 시험 환경에서 다음 순서로 확인한다.

1. 정상 상태에서 `central`의 Ingress와 다른 네임스페이스의 시험용 Ingress(별도 클래스)를 각각 생성·수정한다.
2. 웹훅 연결 장애를 재현하고 같은 요청을 반복한다. `central`은 해당 웹훅 호출 실패로 거부돼야 한다. 다른 네임스페이스는 요청이 성공하고, 해당 요청 전후 API 서버의 웹훅별 호출 지표나 추적 기록에서 `vingress` 호출이 없어야 한다.
3. 웹훅 복구 후 TLS와 엔드포인트를 확인하고 양쪽의 생성·수정 및 기존 ALB 전달을 다시 검증한다.

승인된 폐기 시 외부 연결과 유입을 먼저 정리한다. Controller와 권한을 유지한 채 Ingress·TargetGroupBinding의 Finalizer 처리, ALB·대상 그룹 삭제, 잔여 과금을 확인한다. 이후 클래스와 웹훅, Deployment, 전용 인증서·서비스·RBAC를 정리하고 마지막으로 Terraform 연결과 역할·SG를 회수한다. 다른 사용자가 있는 CRD나 cert-manager를 삭제하지 않는다.
