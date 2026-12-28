# 인프라 호출 인증과 Tenant 검증 해시

**운영 활성화는 보류한다.** 2026년 12월 28일 문한일님과 합의한 내부 API 호출 주체는 `infra.central`이다. [업무 공급표](vault-matrix.md)의 Deployment 27개와 Flyway Job 25개를 유지한다. 인프라 호출 프로세스의 실행 위치와 실행 계정은 미정이다. 운영 네임스페이스, Pod, 새 서비스, 토큰을 만들지 않는다.

## 합의와 백엔드 반영 상태

| 구분 | 확인 결과 |
| --- | --- |
| 합의 완료 | `X-Internal-Service` 값은 `infra`다. `X-Internal-Token`에는 발신자에게만 공급한 `MODUTA_INTERNAL_TOKEN`을 사용한다. Token 값과 헤더 본문은 로그·Git·검증 자료에서 제외한다. |
| 제안 수용 | [Tenant 계약](../scripts/gitops/tenant_checks.py)의 배포 유효성 확인과 철거 직전 승인 확인 두 GET만 허용 후보에 포함한다. Kafka 주체, 실제 ACL과 작업 실행 권한은 별도로 승인한다. |
| 백엔드 구현 대기 | 조사한 [ServiceModule](https://github.com/MoDuTa/backend/blob/e668d201409320e1079ea91929fcfa2f207e8729/common/core/src/main/java/com/moduta/common/core/service/ServiceModule.java)의 19개 모듈에는 `infra`가 없다. [TrustedRequestFilter](https://github.com/MoDuTa/backend/blob/e668d201409320e1079ea91929fcfa2f207e8729/common/web/src/main/java/com/moduta/common/web/auth/TrustedRequestFilter.java)는 등록된 모듈에서 호출자를 찾고 [AllowedCallers](https://github.com/MoDuTa/backend/blob/e668d201409320e1079ea91929fcfa2f207e8729/common/web/src/main/java/com/moduta/common/web/auth/AllowedCallers.java)는 이 모듈 타입으로 권한을 지정한다. 파일 추가만으로 인증할 수 없다. |
| 추가 협의 | 한일님·규성님과 모듈 등록 방식, 인증 처리와 토큰 생성 규격, 각 메서드의 호출자 제한, 공통 코드 담당자와 명세 갱신, [백엔드 #89](https://github.com/MoDuTa/backend/issues/89)의 비밀값·Kafka 목록, 실제 연동 가능 일정을 정한다. 인프라 측은 실행 주체, 전용 VSO 인증 SA, 네임스페이스, 대상 Secret 이름과 회수 책임자를 별도로 승인받는다. |
| 로컬 구현·검증 | [합성 후보](../scripts/gitops/vault_infra.py)와 [회귀 시험](../scripts/gitops/test_vault_infra.py)은 기존 공급안을 메모리에서만 조합한다. 실제 VSO CRD·Kubernetes 스키마, Tenant Kustomize 렌더링, 허용 키와 교체 증빙을 검사한다. |
| 운영 검증 대기 | 백엔드에 호출 주체가 등록되고 세부 권한·발급 방식과 실행 위치를 승인한 뒤 실제 인증, 거부, 재읽기와 회수까지 검증한다. 기존 `prepared.secretsVerified` 및 GitOps 승인 상태를 바꾸지 않는다. |

## 공급 범위

| 항목 | 인프라 발신자 | Tenant 검증자 |
| --- | --- | --- |
| Vault 논리 경로 | `moduta/demo/infra.central` | `moduta/demo/internal-token-hashes` |
| KV v2 mount / VSO path | `moduta` / `demo/infra.central` | `moduta` / `demo/internal-token-hashes` |
| Vault read ACL | `moduta/data/demo/infra.central` | `moduta/data/demo/internal-token-hashes` |
| 동기화 대상 | 합성 입력으로 지정한 Secret의 `MODUTA_INTERNAL_TOKEN` 한 키 | `central/tenant-token-hashes`의 기존 26개 키 및 `infra.central` 한 키 |
| 소비 방식 | 승인 후 전용 호출 주체에만 환경변수로 공급 | `/etc/moduta/hashes/infra.central` 읽기 전용 파일. 디렉터리 전체를 마운트하고 `subPath`를 쓰지 않는다. |

[선행 준비](../kubernetes/vault/README.md)를 따른다. 합성 발신자의 Kubernetes 인증 역할은 주어진 네임스페이스와 VSO 인증 SA 하나만 묶는다. 자기 로그인 토큰 조회·갱신·회수와 위의 한 개 KV 읽기만 허용한다. 다른 서비스와 지역 경로를 열지 않는다. 기존 Tenant VaultAuth를 그대로 사용하고 기존 VaultStaticSecret의 필터만 교체한다. 동일 대상에 공급자를 더 만들지 않는다.

두 후보 모두 `excludeRaw=true`, `refreshAfter=5m`, `rolloutRestartTargets=[]`를 유지한다. Tenant의 `^infra\.central$` 필터는 정확한 키만 통과시킨다. 다른 업무 Secret에는 이 파일을 추가하지 않는다. 공유 KV 경로를 읽는 기존 VSO 인증 역할은 원본 해시 목록 전체를 볼 수 있다. 필터는 대상 Secret의 키를 제한하며 Vault ACL은 경로 단위로 적용된다. 해당 역할과 VSO 리소스 변경 권한을 업무 실행 계정에 주지 않는다.

## 로컬 검토

[오프라인 의존성](../kubernetes/vault/README.md)을 준비한 뒤 저장소 루트에서 실행한다. 아래 `lab-` 이름은 시험 입력이다. `vault` 출력에 비활성 상태, 허용 요청, 정책과 역할이 들어간다. `kubernetes`는 발신자 후보 6개와 기존 Tenant 공급 리소스 교체안 1개를 렌더링한다. 실제 클러스터에 적용하지 않는다.

```bash
for view in check vault kubernetes; do
  python3 -B scripts/gitops/vault_infra.py "$view" \
    --namespace lab-zone --account lab-reader --destination lab-credential
done
```

## 교체와 회수

1. [기존 교체 절차](vault-rotation.md)에 따라 합성 시험에서도 HEAD, 업무 잠금, 승인 유효 기간과 재사용 여부, Tenant 이미지·Pod UID, 공급 후보 지문, 양쪽의 기존 버전을 먼저 대조한다. 실환경에서는 발급 규격과 변경 권한을 별도로 승인받는다.
2. 기존 호출자 키를 보존하고 검증 목록의 `infra.central`에만 신구 검증값을 함께 둔다. 목록의 KV 버전과 Secret 동기화 증빙을 대조한다. [공통 검증기](https://github.com/MoDuTa/backend/blob/e668d201409320e1079ea91929fcfa2f207e8729/common/web/src/main/java/com/moduta/common/web/auth/InternalTokenVerifier.java)는 [기본 1분 주기](https://github.com/MoDuTa/backend/blob/e668d201409320e1079ea91929fcfa2f207e8729/common/web/src/main/java/com/moduta/common/web/auth/InternalAuthProperties.java)로 디렉터리를 재읽는다. 빈 디렉터리 또는 손상된 파일은 이전 값을 유지할 수 있다. 단순 경과 시간으로 판정하지 않고 모든 Tenant Pod에서 재읽기 및 신구 인증 성공을 확인한다.
3. 발신 경로에서 허용한 한 키만 새 KV 버전으로 전환한다. Secret 갱신 후 실행 중인 프로세스가 새 환경변수를 받았는지 별도 확인한다. 자동 교체를 가정하지 않는다. 새 인증 성공과 구 버전 사용처 0건이 확인될 때까지 다음 단계로 넘어가지 않는다.
4. 공유 목록에서 해당 발신자의 구 검증값만 제거하고 새 버전 동기화, 모든 Tenant Pod 재읽기, 구 인증 거부와 신 인증 성공을 다시 확인한다. 구 자격 증명을 발급처에서도 회수한다. 복구 시 직전 정상·미폐기·미유출 값만 별도 재승인하고 새 버전으로 기록한다. 이전 목록 전체를 덮어쓰지 않는다.
5. 호출 주체 자체를 폐기할 때는 호출과 재기동을 차단하고 전용 TokenRequest, Vault 인증 역할과 읽기 권한, 유효 세션, VSO 공급자를 회수한다. 발신 Secret과 실행 중인 원문을 제거한 후 공유 목록의 해당 키만 제거한다. 다른 호출자 정상, 폐기된 호출 거부, 재동기화 후 미생성을 확인한다. 노출 사고는 즉시 차단·폐기를 우선한다.
