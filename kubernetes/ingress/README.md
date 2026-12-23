# demo 공유 내부 ALB

[API](api.yaml)와 [관리자 웹](web.yaml)은 [Kustomize](kustomization.yaml)로 함께 렌더링한다. AWS Load Balancer Controller가 `moduta-demo` IngressGroup의 내부 ALB 한 개, HTTP 80 리스너 한 개, 서비스별 대상 그룹을 관리한다. 두 Ingress의 클래스는 `alb`, 대상 유형은 `ip`다. Service와 EndpointSlice로 선택한 **Pod IP와 대상 포트**에 ALB가 직접 연결한다.

## 경로와 서비스 계약

| 우선순위 | Ingress | Prefix | ClusterIP Service | Pod 포트 | ALB가 확인할 경로 |
| ---: | --- | --- | --- | ---: | --- |
| 10 | `central/api` | `/api` | `central/gateway` 8080 | 8080 | `/actuator/health/readiness` |
| 900 | `central/web` | `/` | `central/admin-web` 80 (제안) | 3000 | `/` |

- **Gateway** — [실행 설정](https://github.com/MoDuTa/backend/blob/ec47a83aa193681d51d4e9c44f9b207f2d3bdb19/gateway/src/main/resources/application.yaml), [기본 포트](https://github.com/MoDuTa/backend/blob/ec47a83aa193681d51d4e9c44f9b207f2d3bdb19/common/core/src/main/java/com/moduta/common/core/deployment/ModutaProperties.java), [공통 probe 설정](https://github.com/MoDuTa/backend/blob/ec47a83aa193681d51d4e9c44f9b207f2d3bdb19/common/core/src/main/java/com/moduta/common/core/deployment/DeploymentEnvironmentPostProcessor.java)과 [백엔드 설계 7.7·7.8](https://github.com/MoDuTa/backend/blob/ec47a83aa193681d51d4e9c44f9b207f2d3bdb19/docs/백엔드_디렉터리_설계.md)을 기준으로 했다. kubelet은 시작 및 생존 확인에 `/actuator/health/liveness`를 사용하고 준비 확인은 ALB와 같은 경로를 사용한다. 외부 의존 서비스 장애가 전체 Pod 재시작으로 이어지지 않도록 한다.
- **관리자 웹** — [이미지 구성](https://github.com/MoDuTa/admin-web/blob/b7bb891ae9df49087783a24587d6d4388efdafaa/Dockerfile)의 컨테이너 포트 3000과 [CI](https://github.com/MoDuTa/admin-web/blob/b7bb891ae9df49087783a24587d6d4388efdafaa/.github/workflows/ci.yml#L52-L56)의 `GET /` HTTP 200 조건을 확인했다. 운영 namespace, Service 이름·포트와 Pod 선택자는 [기존 검증 차트](../../charts/admin-web/values.yaml) 및 중앙 워커 배치를 참고한 제안이다. 웹 담당자와 확정한 뒤 Ingress와 검사를 함께 갱신한다.
- **소유권** — 두 앱의 Deployment와 Service는 향후 `kubernetes/common/`에서 관리한다. [로컬 Service 두 개](../../scripts/fixtures/alb/)는 포트·선택자·이름 대조용이며 배포 목록에 포함하지 않는다. 두 앱을 `moduta.io/role=central` 노드에 배치하고 실제 Service마다 같은 namespace의 대상 Pod만 선택하는지 확인한다. [서비스 주석이 Ingress보다 우선할 수 있으므로](https://kubernetes-sigs.github.io/aws-load-balancer-controller/latest/guide/ingress/annotations/) 앱에서 ALB 설정을 덮어쓰지 않는다.

[Prefix는 슬래시로 나눈 경로 단위로 비교한다](https://kubernetes.io/docs/concepts/services-networking/ingress/#path-types). [Controller의 변환 규칙](https://github.com/kubernetes-sigs/aws-load-balancer-controller/blob/v3.8.0/pkg/ingress/model_build_listener_rules.go#L278-L288)에 따라 `/api`와 `/api/*`를 먼저 평가한다. `group.order`는 규칙의 상대 순서다.

| 로컬 회귀 검사 요청 | 대상 |
| --- | --- |
| `/api`, `/api/`, `/api/me/rental/`, `/api/device/` | Gateway |
| `/`, `/login`, `/seoul`, `/seoul/inventory`, `/_next/static/`, `/apiary`, `/apix` | 관리자 웹 |

ALB에서는 경로를 변경하지 않는다. [Gateway D-GWY-13·15·16](https://github.com/MoDuTa/backend/blob/ec47a83aa193681d51d4e9c44f9b207f2d3bdb19/docs/gateway/Gateway_기능명세서.md#L422-L425)에 따라 Gateway만 선두 `/api`를 한 번 제거하고 중앙·지역 서비스를 선택해야 한다. 예를 들어 `/api/me/rental/`은 서비스에 `/me/rental/`로 도착해야 한다. 경로 검사는 실제 Gateway 처리나 업무 응답 성공을 보장하지 않는다.

## 렌더링과 접근 통제

1. 저장소 루트에서 `./scripts/check-alb.sh`로 합성 입력, Kustomize 렌더링, 스키마와 [회귀 검사](../../scripts/test_alb_ingress.py)를 실행한다. 로컬 검사는 AWS와 Kubernetes에 접속하지 않는다.
2. 승인된 교육기관 demo에서만 [Terraform 구성](../../terraform/modules/alb-controller/README.md)과 [Controller](../controller/README.md)를 준비한다. 승인받은 demo 출력 `alb_controller` 객체를 저장소 밖의 JSON 파일로 전달한다. 아래 명령의 표준 출력이 검토 대상이다.

   ```sh
   python3 scripts/render_alb.py --config "$ALB_CONFIG" --component ingress
   ```

3. 원본 YAML과 단순 Kustomize 출력에는 `ALB_SECURITY_GROUP_ID`와 `WORKLOAD_SUBNET_IDS`가 남아 있어 배포할 수 없다. ID나 서브넷 이름을 수동으로 대체하지 않는다. 실제 계정과 VPC, 두 AZ의 여유 IP, `kubernetes.io/role/internal-elb` 태그와 workload 서브넷 ID를 별도로 대조한다. 형식 검사는 public·data 서브넷인지 판별할 수 없다.
4. ALB 전용 SG는 수신을 모두 차단하고 중앙 워커의 대상 SG에 TCP 8080·3000만 허용한다. 헬스 체크도 같은 포트를 쓴다. 같은 워커에서 해당 포트를 사용하는 다른 Pod도 SG 범위에 들어가므로 선택자와 EndpointSlice를 대조한다. Terraform이 양쪽 SG 규칙을 관리하고 Controller의 백엔드 규칙 관리는 끈다. 부가 NLB나 `LoadBalancer` Service는 만들지 않는다.
5. [IngressGroup](https://kubernetes-sigs.github.io/aws-load-balancer-controller/latest/guide/ingress/annotations/#ingressgroup)은 클러스터 전체에서 이름을 공유한다. [IngressClassParams](../controller/kustomization.yaml)의 `namespaceSelector`로 `alb` 클래스 사용을 `central`로 제한해도, 같은 namespace의 다른 Ingress나 별도 클래스를 통해 더 작은 순번이나 기본 순번 0으로 경로를 가로챌 위험이 있다. 클러스터 전체에서 Ingress 생성·변경·삭제 권한을 승인된 배포 주체에 한정하고 Service, namespace, IngressClass·IngressClassParams 및 대상 그룹 연결 변경 권한도 확인한다. 다른 팀에 위임할 때는 그룹 참여를 위 두 이름에만 허용하는 승인 정책을 먼저 마련한다. 로컬 검사는 클러스터 권한을 강제하지 않는다.

## 승인 후 기동과 복구

- **기동** — Webhook TLS와 Controller 준비 상태를 확인한다. `central` namespace의 [Pod readiness gate](https://kubernetes-sigs.github.io/aws-load-balancer-controller/latest/deploy/pod_readiness_gate/) 주입 라벨 `elbv2.k8s.aws/pod-readiness-gate-inject=enabled`를 확인하고 두 실제 Service, Ingress, IP 대상 TargetGroupBinding이 준비된 후 Pod를 생성한다. 이미 생성된 Pod에는 자동으로 주입되지 않는다. 각 Pod의 gate와 대상 그룹의 등록·정상 상태를 확인한다.
- **상태 확인** — HTTP `traffic-port`에서 200만 정상으로 본다. 확인 간격은 15초, 제한 시간은 5초, 정상 복귀와 비정상 전환 기준은 각각 연속 2회다. 신규 등록과 정상 복귀를 구분해 관찰한다. 인증 요구나 리디렉션으로 200 이외의 상태가 나오면 앱의 probe 경로와 대상 포트, SG부터 점검한다.
- **순차 교체** — 향후 앱은 여유 용량을 확인하고 `maxUnavailable: 0`, `maxSurge: 1`을 우선 검토한다. 새 Pod의 등록·정상 판정과 준비 완료 후 이전 Pod를 종료한다. EndpointSlice에서 종료 중인 Pod가 라우팅에서 제외되고 [대상 등록 해제](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/edit-target-group-attributes.html)가 시작되면 새 요청을 멈추고 진행 중인 요청을 마칠 시간을 둔다. 등록 해제 지연은 75초다. 앱의 `preStop`, 정상 종료 대기와 `terminationGracePeriodSeconds`는 등록 해제 전파 및 장기 요청 실측을 반영해 확정한다. Pod가 먼저 종료되면 요청이 실패할 수 있다.
- **장애** — 단일 Pod 장애 시 대체 대상이 없어 중단될 수 있다. [등록 대상 모두가 비정상인 경우](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/target-group-health-checks.html)에도 ALB가 요청을 전달할 수 있다. 배포를 중지하고 직전 정상 이미지·설정으로 복원해 실제 응답과 대상 상태를 함께 확인한다. 평시 중앙 워커 한 대에서 같은 노드의 복수 Pod는 노드 장애를 견디지 못한다. 장애 시험 전에는 두 AZ 각각에 준비된 중앙 워커와 Gateway Pod가 있는지 확인한다.
- **Controller 재기동** — 기존 ALB 식별자·DNS와 대상 그룹, 리스너·규칙 및 두 경로의 응답을 기록해 재기동 전후에 대조한다. 이상이 있으면 Controller 로그와 Pod Identity, Webhook 및 그룹 공통 주석의 충돌부터 확인한다. Ingress를 삭제해 복구하지 않는다.
- **제거** — 그룹명을 바꾸면 새 ALB가 생길 수 있다. 마지막 Ingress가 사라지면 삭제 보호 설정도 무시되고 ALB가 삭제될 수 있다. 승인 후 외부 연결 해제와 유입 중단을 먼저 확인하고 Controller가 동작하는 동안 Ingress부터 제거한다. Finalizer와 대상 그룹 연결, ALB·대상 그룹 정리를 확인한 뒤 Controller, IAM 및 SG를 정리한다. 정체된 Finalizer를 강제로 지우지 않는다.

## 후속 외부 연결

CloudFront·WAF·VPC Origin은 이번 구성에 없다. 외부 연결 전에 다음을 별도 승인하고 검증한다.

- [VPC Origin 전용 SG 절차](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/private-content-vpc-origins.html)에 따라 필요하면 IPv4 CloudFront 원본 전용 관리형 접두사 목록에만 리스너 포트를 임시 개방한다. 연결 후 AWS가 만든 CloudFront 서비스 관리 SG를 소스로 허용하고 정상 통신을 확인한 뒤 임시 규칙을 제거한다. 서비스 관리 SG 자체를 편집하지 않는다.
- 내부 HTTP 80 구간의 평문 전송 허용 여부를 먼저 검토한다. 암호화가 필요하면 인증서와 HTTPS 리스너 및 원본 설정을 함께 승인받는다. 직접 외부 수신, 관리자 IP 허용 목록 또는 VPC 전체 허용은 사용하지 않는다.
- CloudFront에서 인증 요청 캐시를 끄고 `Authorization`, `X-Tenant-ID`, `CloudFront-Viewer-Address`의 Gateway 전달을 확인한다. 인증 원문은 로그에 남기지 않는다. 25MB 본문과 60초 응답 대기 시험을 포함한다. ALB [연결 유휴 제한](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/edit-load-balancer-attributes.html)은 75초로 여유를 두었으며 각 계층의 응답 시간 한도는 별도로 확인한다.
- CloudFront WAF에서 과도한 요청과 외부 `/api/device/*`의 단건 차단을 시험한 뒤 공개한다. 지금은 ALB의 해당 경로가 Gateway로 연결된다. 단말 시뮬레이터는 내부 Gateway에 직접 연결한다.
