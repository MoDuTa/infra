# Vault와 서비스별 Secret 운영 기준

중앙·서울·대전이 같은 EKS를 쓴다. 각 업무 Pod는 Vault에 접속하지 않고 VSO가 자기 네임스페이스에 동기화한 Secret의 지정 키와 읽기 전용 파일만 받는다. 이 저장소는 **설치와 공급 후보를 오프라인으로 생성하고 검사**한다. 비밀값, 운영 승인, 실제 클러스터 상태는 저장하지 않는다.

| 구분 | 현재 범위 |
| --- | --- |
| 코드 구현 | [플랫폼 설치 후보](../kubernetes/vault/README.md), [공급표](vault-matrix.md), Vault 역할·정책과 Kubernetes 리소스, Kustomize 참조 전환 후보 |
| 로컬 모의 검증 | 고정 차트와 실제 CRD, 합성 데이터 변환, 배포·복구 출력, 권한 오류, [교체·회수 증빙](vault-rotation.md) 검사 |
| 추가 협의 | [서비스 코드와 키 대조](vault-compatibility.md), Kafka 인증 키, 관리자 웹·AI, notification 외부 키, 서비스별 암호화 키, 기존 Secret 이관 일정 |
| 운영 전 필수 | 별도 보안·비용 승인, 실제 TLS·저장소·접근 경계, 장애 복구, 모든 수신자의 재독, 실제 동기화와 배포 증빙 확보 |

## 인프라 내부 호출

[infra.central 인증 후보](vault-infra.md)는 합의된 배포 주체 `infra-deployer`만 사용하며 별도 합성 입력으로 검증한다. Gateway 검증 Job에는 인프라 내부 호출 토큰을 공급하지 않는다. 두 Pod를 검증할 때는 동일한 일반 시민 세션의 Access Token만 제한적으로 전달한다. Tenant 해시 목록만 기존 주소 26개와 이 발신자 1개로 확장한다. [두 GET](tenant-checks.md)과 [일반 업무 이벤트 8종](tenant-topics.md)의 접근 범위, [중단·철거 이력](deployment-decision.md#5-요청-순서가-바뀌어도-이전-배포를-막는-기준)을 함께 대조한다. 기존 업무용 공급표와 운영 입력은 유지한다.

## 로컬 재현

[검사 환경 준비](../argocd/README.md#로컬-검사) 후 저장소 최상위에서 실행한다. 출력은 승인자가 검토할 값 없는 자료다. `kubernetes`는 여러 문서의 YAML, `vault`는 인증 설정과 역할, HCL 정책을 포함한 JSON이다. 파일 전체를 설치 입력으로 사용하지 않는다.

```sh
python3 -B scripts/gitops/vault_platform.py
python3 -B scripts/gitops/vault_contract.py check
python3 -B scripts/gitops/vault_contract.py matrix
python3 -B scripts/gitops/vault_contract.py vault
python3 -B scripts/gitops/vault_contract.py kubernetes
python3 -B scripts/gitops/vault_consumers.py seoul/rental-regional
python3 -B scripts/gitops/vault_consumers.py seoul/rental-regional --restore
./scripts/check-gitops.sh
```

`python3 -B scripts/gitops/vault_contract.py activation`은 미확정 항목을 나열하고 종료 코드 2로 차단한다. 실제 승인 기능이나 운영 모드는 없다. `lab=True`의 Kafka 표식은 회귀 시험 전용이며 CLI 공급 출력에는 없다. 로컬·CI 모두 [동일한 시험 탐색](../scripts/check-gitops.sh)을 쓴다. 기존 CI가 받던 Argo CD·Kubernetes 스키마에 Helm과 HashiCorp 차트가 없어 같은 작업에서 고정 배포물 준비와 ShellCheck를 추가했다.

## 권한과 공급 순서

1. 플랫폼·보안 담당자가 [설치 절차](../kubernetes/vault/README.md)에 따라 독립된 TLS와 CA, 암호화 PVC, 봉인 해제와 감사·복구 절차를 준비한다. 기존 Terraform과 서비스용 Argo CD의 소유 범위에 추가하지 않는다. 클러스터 전체 Secret을 읽을 수 있는 VSO의 감시 권한과 네임스페이스별 Secret 생성 제한을 승인·시험하기 전엔 설치하지 않는다.
2. 플랫폼 관리자는 KV v2 마운트 `moduta`와 인증 마운트 `kubernetes`를 확인한다. [생성기](../scripts/gitops/vault_contract.py)의 `config`는 `auth/kubernetes/config`, `policies`의 각 HCL은 `sys/policies/acl/{이름}`의 policy, `roles`의 각 객체는 `auth/kubernetes/role/{이름}`의 승인 후보이다. 기존 마운트 버전과 동명 정책·주체를 대조하고 차이가 있으면 덮어쓰지 않는다. `pendingReplay`는 보류 내역이다. 승인 전 재전송 역할·SA·TokenRequest·Secret을 만들지 않는다.
3. `VaultConnection`은 각 네임스페이스의 검증된 CA와 내부 서버 이름으로 TLS를 확인한다. VSO가 전용 SA에 대해 audience `vault`, 600초 TokenRequest를 보낸다. Vault 서버의 단기 reviewer 토큰과 로컬 CA로 Kubernetes API가 TokenReview 시 issuer를 검증한다. Vault 역할은 audience, 정확한 SA 하나와 네임스페이스 하나를 대조한다. 업무 및 Flyway 실행 SA는 별도이며 토큰 자동 마운트를 끈다.
4. Vault 로그인 토큰의 TTL은 10분, 최대 30분이다. 기본 정책을 끄고 자기 토큰 조회·갱신·폐기만 명시한다. 만료 전 갱신과 최대 수명 이후 재인증을 시험한다. 예를 들어 서울 업무 `region-001-vso-rental-app` 정책은 `moduta/data/demo/rental.region-001`과 공용 해시만 읽는다. VSO에는 `mount: moduta`와 상대 경로 `demo/rental.region-001`을 구분한다. Flyway 역할은 해당 주소의 `demo/flyway/` 하위 한 경로만 읽는다. 서울·대전·중앙의 Vault 읽기, 토큰 발급, 목적지 변경을 각각 교차 거부 시험한다.
5. [담당자별 승인 목록](vault-compatibility.md)에 따라 인프라팀이 내부 값을 등록한다. 외부 경로는 별도로 초기 버전과 소유자를 준비한다. account만 `patch-account.central`을 지정 담당자에게 제한적으로 연결할 수 있다. 현재 버전을 별도 확인하고 CAS와 JSON merge patch로 허용 키만 변경한다. 신규 경로 생성, 조회, 전체 교체, null을 통한 삭제를 허용하지 않는다. KV ACL은 같은 경로 안에서 키별 변경이나 null을 구분할 수 없으므로 쓰기 전 승인·입력 검증과 변경 감사를 별도로 집행한다. 필요하면 발급 주체별 경로를 다시 나눈다.
6. VSO의 연결·인증과 RBAC를 먼저 확인하고 등록된 경로만 공급한다. 26개 업무, 26개 해시, 25개 Flyway, account 외부 1개로 총 78개다. 5분 주기는 정기 읽기 평균 약 0.26건/초를 가정한 시작점이다. 초기 동시 조정, 갱신, 실패 재시도와 kubelet 전파 지연은 별도로 관측한다. 긴급 폐기 때 다음 주기를 기다리는 것만으로 대응하지 않는다.
7. 필터는 전체 이름 일치이며 원본 응답을 제외한다. 템플릿 결과에는 includes가 적용되지 않으므로 템플릿과 외부 변환 참조를 거부한다. 필터는 예상 밖 키를 걸러도 누락·빈 값은 보장하지 못한다. 등록 전과 공급 후 모두 승인 집합·형식·중복과 키별 비어 있지 않음을 권한 있는 독립 주체가 확인한다. 합성 시험 함수에 실제 값을 전달하지 않는다.

## 운영 입력 전환과 검증

- [기존 생성 규칙](../scripts/gitops/manifests.py)의 `desired()`와 [AppProject](../scripts/gitops/catalog.py)의 허용 목록을 유지한다. 서비스 프로젝트에 Secret·VSO·RBAC 관리 권한을 주지 않는다. 일반 애플리케이션은 Deployment·Job·Service, 중앙은 추가로 ConfigMap만 관리한다. 선행 SA와 CA·DB 공개 설정, 공급 리소스는 플랫폼 소유다.
- SA와 RBAC만으로 같은 네임스페이스의 다른 Pod가 Secret을 마운트하는 것을 막을 수 없다. 승인된 배포자만 워크로드를 작성하게 하고, 별도 관리자만 VSO 리소스와 인증 참조를 변경하게 한다. VSO 쓰기 주체와 검토·승인자도 분리한다. 최상위 create는 RBAC의 resourceNames로 제한할 수 없다. 서비스별 참조·SA·볼륨·환경 변수, 목적지 소유자 및 허용 이름을 강제하는 admission 통제와 우회 거부 시험이 필요하다. 임의 Job, 디버그 컨테이너, exec, 토큰 요청 등 우회 경로도 점검한다.
- 플랫폼은 별도 승인된 demo RDS 직접 엔드포인트와 실제 주소를 대조한다. [public_db](../scripts/gitops/vault_consumers.py)는 두 입력이 일치할 때만 URL 두 개를 가진 공개 ConfigMap을 만든다. URL의 자격 증명과 임의 쿼리를 금지한다. 공개 CA와 사용자명 계산은 [DB 연결 규격](vault-compatibility.md#db와-flyway)을 따른다. 기존 동명 Flyway Secret의 인수는 소비 중지와 복구 준비, 소유자 승인 후 별도 이관한다. `overwrite`로 강제 인수하지 않는다.
- 기존 서비스별 승인·잠금과 증빙을 유지한다. 실제 전환 시 별도 심사로 생성기, 기준 출력, 승인 지문과 복구 입력을 함께 변경한다. 검토용 패치를 기존 운영 파일에 직접 쓰지 않는다. 기존 이미지가 이전 참조를 요구하는 동안은 해당 복구 절차를 검증하고 신규·구 공급자가 동시에 쓰지 않도록 한다. Flyway PreSync 성공 전 업무 교체를 금지하고 복구 모드에서 Job을 다시 만들지 않는다.
- VSO 1.6.2의 `metadata.generation`, `status.lastGeneration`, 최신 Ready·동기화 조건과 실패 이벤트를 함께 대조한다. [컨트롤러의 쓰기 실패 경로](https://github.com/hashicorp/vault-secrets-operator/blob/v1.6.2/controllers/vaultstaticsecret_controller.go)에서 직전 성공 상태가 남을 수 있다. 시각, KV 버전, 실제 Secret UID·소유자·resourceVersion·키 집합, 최신 성공 관측과 오류 해소까지 입증해야 한다. 동기화 오류나 증빙 누락 시 교체를 중지한다. 보관하는 증빙에는 값, 해시 원문, Secret 본문을 넣지 않는다.
- [교체·회수 모의 검증](vault-rotation.md)은 현재 실행 중인 각 Pod의 성공까지 확인하는 절차다. VSO 자동 재시작은 비활성이다. 지자체 추가·중단·철거 시 주소 목록과 모든 수신자를 재검토하고 타 지역의 자격 증명과 정상 동작이 보존되는지 확인한다. 모의 성공으로 `prepared.secretsVerified`를 변경하지 않는다.

## 자원과 후속 시험

[Zipkin 포함 산정](pod-capacity.md)의 플랫폼 15개에 서버와 VSO 각 1개가 이미 포함된다. 별도 사이드카를 추가하지 않는다. 플랫폼 단일 워커의 추정 여유 150m·2,544Mi는 실측 보장이 없다. 중앙의 기본 용량 부족과 장애 시 단일 Vault 중단 위험이 남는다. 서울 리전 demo, sandbox 로컬 전용, 개인 프리티어 미사용, 워커 기본 5대·최대 10대와 별도 Kafka 1대, NAT 2개·EIP 2개·S3 Gateway Endpoint 1개를 유지한다. 신청액 72시간 세전 267.78 USD에 새 디스크·보존·백업·키 비용을 임의 합산하지 않는다. 추가 gp3 총 10Gi와 운영 비용은 별도 승인 대상이다.

승인 뒤에는 실제 저장 암호화, 인증서 교체, 네트워크 차단, 토큰 만료·폐기, 배포 단위 간 접근 거부, DB 및 Kafka·Redis ACL, Flyway 실패·복구, 전체 Pod 재독과 이전 토큰 거부, 단일 노드 장애와 백업 복원, 감사 디스크 고갈, 동시 갱신 부하와 철거 후 재생성 차단을 시험한다.

## 공식 기준

[VSO API](https://developer.hashicorp.com/vault/docs/deploy/kubernetes/vso/api-reference) · [변환과 필터](https://developer.hashicorp.com/vault/docs/deploy/kubernetes/vso/secret-transformation) · [Kubernetes 인증](https://developer.hashicorp.com/vault/docs/auth/kubernetes) · [KV v2 부분 수정](https://developer.hashicorp.com/vault/api-docs/secret/kv/kv-v2) · [Kubernetes Secret](https://kubernetes.io/docs/concepts/configuration/secret/)
