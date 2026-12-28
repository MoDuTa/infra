# Vault와 VSO 선행 설치 검토

**운영은 비활성 상태다.** 플랫폼 담당자가 EKS 내부에서 Vault를 운영하고 Vault Secrets Operator(VSO)가 업무별 Kubernetes Secret을 공급하는 구성이다. 이 경로는 일반 서비스의 Argo CD 동기화 대상에 포함하지 않는다. Terraform은 기존 AWS 자원만 관리한다. 이 저장소의 명령은 공개 배포물 취득, 로컬 렌더링과 검사까지만 수행한다.

[업무별 경로·키·정책](../../docs/vault-matrix.md), [기존 소비 규격과 전환 조건](../../docs/vault-compatibility.md), [교체와 회수](../../docs/vault-rotation.md)를 함께 확인한다.

## 고정 배포물과 로컬 검증

| 구성 | 공식 chart | 컨테이너 | 릴리스 / 네임스페이스 | 요청 → 상한 |
| --- | --- | --- | --- | --- |
| [Vault](platform/server-values.yaml) | vault 0.35.0 | hashicorp/vault:2.2.2 | vault / vault | 100m·256Mi → 500m·512Mi |
| [VSO](platform/operator-values.yaml) | vault-secrets-operator 1.6.2 | hashicorp/vault-secrets-operator:1.6.2 | vso / vault-secrets-operator | 50m·128Mi → 250m·256Mi |

[HashiCorp 공식 색인](https://helm.releases.hashicorp.com/index.yaml)의 버전과 SHA-256을 [취득 스크립트](../../scripts/fetch-vault.sh)와 [오프라인 검사기](../../scripts/gitops/vault_platform.py)에 고정했다. VSO는 chart, 공개 소스와 CRD를 함께 대조한 1.6.2를 사용한다. 버전 변경 시 모두 다시 대조하고 기존 CRD의 served·storage·storedVersions와 변환 필요성 및 이전 버전 복귀 가능성을 먼저 검토한다. 운영에서는 이미지 출처와 실제 digest도 별도 승인한다.

기존 [GitOps 로컬 검증](../../argocd/README.md)의 Python 환경, kubectl v1.36.1, `ALB_SCHEMA_DIR`, `GITOPS_SCHEMA_DIR`을 준비한 뒤 저장소 루트에서 실행한다. 새 임시 경로를 사용한다. 첫 취득에서만 공개 인터넷을 사용한다. PATH에 Helm v3.22.2가 없으면 해당 운영체제용 공식 압축본의 SHA-256을 확인하고 임시 경로 안에만 설치한다.

```bash
export VAULT_CHART_DIR="$(mktemp -d)"
./scripts/fetch-vault.sh
python3 -B scripts/gitops/vault_platform.py
python3 -B scripts/gitops/vault_platform.py --render crds
python3 -B scripts/gitops/vault_platform.py --render server
python3 -B scripts/gitops/vault_platform.py --render operator
python3 -B scripts/gitops/vault_contract.py check
./scripts/check-gitops.sh
```

- `helm lint --strict`와 `helm template`은 검증한 로컬 chart와 Kubernetes 1.36.1을 사용한다. 테스트 및 설치 훅은 출력하지 않는다. 기본 리소스와 CRD 정의는 Kubernetes OpenAPI로 검사한다. VSO CRD 8개 중 사용을 승인한 `VaultConnection`, `VaultAuth`, `VaultStaticSecret`의 실제 `secrets.hashicorp.com/v1beta1` 스키마로 필드, 필수값, 타입과 중첩 위치를 검사한다. 미지원 종류와 알 수 없는 설정은 거부한다.
- **설치 검토 단위는 후처리를 마친 출력 전체다.** values만 직접 설치하면 준비 검사와 별도 RBAC가 빠진다. 서버의 chart 기본 준비 검사는 인증서 검증을 생략하므로 비활성화하고, 최종본에 CA·SNI를 검증하는 `vault status`를 넣는다. 봉인 상태에서 재시작을 반복하는 liveness 검사는 두지 않는다.
- VSO는 기본 전역 쓰기 RBAC, 자동 CRD 변경, 기본 인증과 기본 연결을 끈다. 후처리에서 사용하지 않는 metrics proxy와 Service를 제거한다. manager의 metrics는 loopback에서만 수신하고, 별도 위임 인증 권한을 주지 않는다. 원본 응답 제외, 캐시 비영속화, 동시 처리 4개를 고정한다. 무중단 교체를 보장하지 않는 `Recreate` 방식이다.
- 로컬 시험은 실제 동기화, 발급, 갱신, 권한, 이미지 기동, 노드 여유를 증명하지 않는다. `prepared.secretsVerified`와 배포 승인을 바꾸지 않는다.

## 승인과 선행 조건

1. 플랫폼 담당자가 전용 네임스페이스 두 곳, 운영 진입 경로, 담당자별 권한과 감사 범위를 확정한다. `moduta.io/role=platform`에는 기존과 같이 추가 toleration이 없다. [13차 용량](../../docs/pod-capacity.md)의 서버 1개와 VSO 1개를 그대로 쓴다. 요청 합계 150m·384Mi, 상한 합계 750m·768Mi다. 시스템 예약량과 다른 플랫폼 Pod를 포함해 재기동 시 여유, OOM, Pending, 캐시 초기 부하와 노드 장애를 실측한다. 기존 중앙 용량 부족 가능성도 유지한다.
2. Vault는 비루트 프로세스와 `disable_mlock=true`를 사용하므로 노드 swap과 코어 덤프를 금지하고 확인한다. EKS Secret 저장 시 암호화와 접근 감사, 백업 보호도 검증한다. Vault 자체의 저장 암호화 범위와 Kubernetes로 복사된 Secret의 보호 범위가 다르다.
3. 비용 승인 후 플랫폼 담당자가 EBS CSI와 별도 `vault-encrypted-gp3` StorageClass의 `encrypted=true`, `WaitForFirstConsumer`, `Retain`, 허용 AZ를 검증한다. 데이터와 감사를 각각 5Gi RWO로 분리하고 축소·삭제 시 PVC도 보존한다. 클래스 이름만으로 암호화를 보장할 수 없어 실제 볼륨과 키를 확인한다. EBS 2개 총 10Gi, 보존 기간, 스냅샷·로그 보관, 별도 KMS 키 사용 시 키·요청 비용을 추가 검토한다. PVC와 스냅샷은 72시간 이후에도 비용이 발생할 수 있다. EC2 증설, 추가 결제, 기존 신청 **72시간·세전 267.78 USD** 변경은 승인되지 않았다.
4. 보안 담당자가 Vault 외부의 승인된 PKI에서 `vault.vault.svc` SAN이 있는 서버 인증서와 개인키를 공급한다. `vault`의 `vault-server-tls`에 `tls.crt`(중간 체인 포함), `tls.key`, `ca.crt`를 선행 등록한다. 파일은 Pod에 읽기 전용으로 마운트한다. 각 VaultConnection 네임스페이스의 `vault-ca`에는 검증한 `ca.crt`만 공급한다. 이 자료를 VSO가 직접 만들지 않는다. 지문과 유효 기간을 별도 경로로 대조한다. CA 교체는 양쪽에 구·신뢰 CA를 함께 배포한 후 서버 교체, 재로딩과 재인증 검증, 이전 CA 제거 순서로 진행한다.
5. 외부 Ingress, NodePort, 외부 LoadBalancer를 만들지 않는다. ClusterIP `https://vault.vault.svc:8200`에 VSO 네임스페이스와 manager Pod 라벨을 동시에 맞춘 TCP 8200만 허용한다. 내부 헤드리스 서비스는 StatefulSet용이다. EKS 네트워크 정책 집행 여부와 합산 허용 규칙, DNS·API 서버 통신, 일반 Pod의 접근 거부를 시험한다. 운영자는 별도 승인한 감사 대상 관리 세션으로 Vault Pod 내부에서 인증서 검증을 유지한다.

## 권한 검토

- 서버 계정 `vault/vault`는 TokenReview 생성만 허용한다. Kubernetes 인증에는 Pod에 투영된 단기 토큰과 로컬 API CA를 사용한다. 장기 reviewer JWT를 Git이나 설정에 넣지 않는다. [Kubernetes 인증](https://developer.hashicorp.com/vault/docs/auth/kubernetes)에서 issuer 검증을 API 서버의 TokenReview에 맡긴다. 클러스터 issuer와 audience를 사전 대조하고 타 클러스터, 다른 audience, 만료 토큰 거부 및 reviewer 토큰 교체 후 재인증을 시험한다.
- VSO 계정은 `vault-secrets-operator/vso-vault-secrets-operator-controller-manager`이다. [공식 구현](https://github.com/hashicorp/vault-secrets-operator/blob/v1.6.2/main.go)은 CR 컨트롤러와 [Secret 캐시](https://github.com/hashicorp/vault-secrets-operator/blob/v1.6.2/helpers/client.go)를 클러스터 범위에서 실행한다. 7종 CR 읽기, Secret 및 ServiceAccount의 전역 `list/watch`만 부여한다. **이 권한은 다른 네임스페이스의 Secret 값도 읽을 수 있다.** 캐시 라벨 필터와 메타데이터 감시는 권한 경계가 아니다. 보안 담당자가 클러스터 전체 신뢰 범위를 승인하기 전에는 설치를 중지한다. 승인이 어려우면 전용 클러스터 격리 또는 네임스페이스 한정 감시를 지원하는 방식부터 재검토한다.
- [VSO 캐시 초기화](https://github.com/hashicorp/vault-secrets-operator/blob/v1.6.2/vault/client_factory.go)는 `none`도 이전 캐시 정리를 시도한다. 전용 operator 네임스페이스에만 HMAC용 Secret 생성과 지정 이름 조회, 캐시 정리용 `deletecollection`, 리더 Lease와 이벤트 권한을 둔다. 집합 삭제는 RBAC로 라벨 범위를 강제할 수 없으므로 여기에 다른 비밀을 두지 않는다.
- 업무 네임스페이스의 [별도 권한](../../scripts/gitops/vault_contract.py)은 대상 인증 SA 조회와 TokenRequest 생성, CA 조회, Secret 공급, 허용 CR 조정에 사용한다. SA JWT는 audience `vault`, 600초다. Vault 역할도 같은 SA·네임스페이스·audience로 고정한다. 갱신 가능한 로그인 토큰은 TTL 10분, 최대 30분이며 자기 토큰 조회·갱신·회수 권한만 KV 읽기에 추가한다. 업무 및 Flyway 실행 SA에는 이 권한을 주지 않는다.
- [RBAC 제약](https://kubernetes.io/docs/reference/access-authn-authz/rbac/)으로 Secret 최상위 생성은 이름 제한이 불가능하다. 같은 네임스페이스에서 임의 Pod를 만들거나 수정할 수 있는 사람도 Secret을 마운트할 수 있다. 승인된 공급자, 대상 이름, 종류, 소유자, CR spec·참조 불변성, 워크로드별 SA와 마운트를 강제할 admission 정책과 위반 시험이 선행 조건이다. 사람의 CR 작성, 인증 변경, Secret 복구·삭제, Pod 작성 및 exec 권한을 분리한다. VSO에 전역 Secret 쓰기, 워크로드 수정, 전역 TokenRequest를 주지 않는다.

## 승인 후 최초 기동

1. 서명된 검토본과 이미지를 다시 대조한다. 플랫폼 담당자가 CRD 8개의 Established 및 스키마, 서버 묶음의 RBAC·네트워크·PVC·TLS 순으로 확인한다. 단일 file 저장소에서 초기화 전과 봉인 중에는 Ready가 되지 않는다. 서비스가 준비되지 않은 시점에는 승인된 Pod 내부 관리 경로를 이용한다.
2. 최초 신규 저장소임을 이중 확인한다. 기존 PVC가 비어 보이면 즉시 멈추고 연결 대상을 조사한다. [최초 초기화](https://developer.hashicorp.com/vault/docs/commands/operator/init)는 한 번만 한다. Shamir 분할 수·임계값과 서로 다른 보관자를 정하고 보관자별 공개키 및 초기 root용 별도 공개키로 암호화해 인계한다. 키 조각, 초기 토큰, 복호화 결과는 명령 인자·Git·CI·터미널 녹화·업무 Secret에 남기지 않는다. 담당자들이 독립된 보안 입력으로 임계값만큼 봉인을 해제한다.
3. 보안 담당자가 우선 [file 감사 장치](https://developer.hashicorp.com/vault/docs/audit/file)를 `/vault/audit/audit.log`에 활성화한다. 원문 로깅을 끄고 HMAC을 유지하며 파일 권한 0600, 최소 열람권, 별도 암호화 반출·보존 기한과 위변조 검사를 적용한다. 정상·거부 요청 감사 기록을 확인한다. 요청 경로와 메타데이터도 보호한다. 용량 경보와 회전 후 SIGHUP으로 파일 재개방을 확인한다. 단일 장치 쓰기 장애는 Vault 요청을 중단시킬 수 있어 독립된 두 번째 장치의 비용과 운영을 검토한다.
4. 보안 담당자가 개인별 관리 인증과 제한 정책, 긴급 복구를 시험하고 초기 root 토큰을 폐기한다. 위임받은 관리자가 KV v2 `moduta`, Kubernetes 인증과 검증된 정책·역할을 준비한다. 업무 소유자가 승인한 비밀을 보안 채널로만 등록한다. 운영자용 인증과 서비스 인증을 섞지 않는다.
5. 운영자 묶음과 업무별 선행 권한·CR을 검토한다. VSO 기동, 리더 선출, TokenRequest → TokenReview → Vault 로그인, 허용 경로 동기화와 교차 읽기 거부를 시험한다. 갱신 주기 5분과 토큰 만료를 지나서 재확인한다. 동기화 상태·대상 UID·버전·키 집합·감사 시각만 기록하고 실제 값을 남기지 않는다. [교체 시험](../../docs/vault-rotation.md)까지 통과하고 별도 배포 승인을 받은 뒤에만 업무를 전환한다.

## 장애와 복구

- 단일 [file 저장소](https://developer.hashicorp.com/vault/docs/configuration/storage/filesystem)는 HA를 지원하지 않는다. 서버나 노드가 멈추면 신규 동기화·갱신이 중단된다. 기존 Secret과 Pod에 읽힌 값은 남을 수 있다. 배포·비밀 교체를 동결하고 인증서, 준비 검사, 봉인 상태, PVC·AZ, 감사 디스크와 권한을 순서대로 조사한다. 재기동 후 기존 저장소를 확인하고 재초기화 없이 봉인을 해제한다. VSO만 멈춘 경우 캐시 초기화 권한과 리더 Lease부터 확인한다.
- 복구 시점과 허용 중단 시간을 먼저 합의한다. 계획 점검에서 쓰기와 공급을 중지하고 Vault를 정상 종료한 뒤 데이터 PVC의 일관된 암호화 백업과 감사 이력을 분리 보관한다. 파일 저장소에는 Raft 전용 스냅샷 절차를 쓰지 않는다. 버전, 볼륨 ID·AZ, 백업 시각, 무결성, 복호화 및 봉인 해제 담당자를 기록한다. 키 조각은 백업과 분리한다.
- 격리 환경에서 동일 버전과 복제 PVC로 복구를 시험한다. 기존 저장소 확인, 봉인 해제, 감사 장치, 정책·역할, 승인된 최신 KV 버전, 폐기된 권한의 재등장 여부, 동기화와 타 지역 거부를 대조한다. 손실 범위는 원본 담당자와 재등록하고 노출 가능성이 있는 값은 재발급한다. 단일 활성 서버와 재동기화 증빙을 확인한 후 재개한다. AZ 장애 대응, 다중 노드 Raft 전환, 자동 봉인 해제와 추가 인프라는 비용·보안 승인과 별도 시험이 필요하다.

[Vault Helm 설정](https://developer.hashicorp.com/vault/docs/deploy/kubernetes/helm/configuration) · [VSO 설치와 변경](https://developer.hashicorp.com/vault/docs/deploy/kubernetes/vso/installation) · [Vault 운영 보안](https://developer.hashicorp.com/vault/docs/concepts/production-hardening) · [Kubernetes Secret](https://kubernetes.io/docs/concepts/configuration/secret/)
