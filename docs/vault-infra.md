# 인프라 호출 인증과 Tenant 검증 해시

**운영 활성화는 보류한다.** 인프라 내부 API 호출 주체는 `infra.central`이다. [업무 공급표](vault-matrix.md)의 Deployment 27개와 Flyway Job 25개를 유지한다. 실행 위치와 계정은 제안 단계다. 운영 네임스페이스, Pod, 새 서비스, 토큰을 만들지 않는다.

## 합의와 백엔드 반영 상태

| 구분 | 확인 결과 |
| --- | --- |
| 합의 완료 | [백엔드 #243](https://github.com/MoDuTa/backend/issues/243)과 [#259](https://github.com/MoDuTa/backend/issues/259)에 따라 `ServiceModule.INFRA`는 호출 전용이다. 기존 19개 모듈의 기동·라우팅 대상을 유지한다. [배포 유효성 확인](https://github.com/MoDuTa/backend/issues/245)과 [철거 승인 확인](tenant-checks.md)의 두 GET에만 `@AllowedCallers(INFRA)`를 적용한다. |
| 백엔드 구현 대기 | 대조한 [ServiceModule](https://github.com/MoDuTa/backend/blob/ffdf86abfd0df041ff51145f16f02991e24ccef5/common/core/src/main/java/com/moduta/common/core/service/ServiceModule.java)에는 아직 `infra`가 없다. [TrustedRequestFilter](https://github.com/MoDuTa/backend/blob/ffdf86abfd0df041ff51145f16f02991e24ccef5/common/web/src/main/java/com/moduta/common/web/auth/TrustedRequestFilter.java#L136)와 [AllowedCallers](https://github.com/MoDuTa/backend/blob/ffdf86abfd0df041ff51145f16f02991e24ccef5/common/web/src/main/java/com/moduta/common/web/auth/AllowedCallers.java)의 공통 인증 변경과 명세는 한일님이 준비하고 규성님이 리뷰한다. 규성님이 [#89](https://github.com/MoDuTa/backend/issues/89)에 비밀값과 Kafka 권한 목록을 반영한다. |
| 인프라 로컬 구현·모의 시험 | [합성 후보](../scripts/gitops/vault_infra.py)와 [회귀 시험](../scripts/gitops/test_vault_infra.py)은 실제 VSO CRD·Kubernetes 스키마와 Tenant Kustomize 렌더링, 허용 키, 교체 증빙, 요청 헤더·경로와 인증 거부를 검사한다. |
| 제안·협의 대기 | 실행 위치와 계정, 전용 VSO 인증 SA, 대상 Secret 이름, 통신 허용 목록, Kafka 계정·그룹·ACL, 회수 책임자, 승인·재승인 이력과 연동 일정을 확정해야 한다. |
| 운영 검증 대기 | AWS 승인과 백엔드 구현 이후 실제 통신 범위, 인증·거부, 모든 Pod의 재읽기와 회수를 시험한다. 기존 `prepared.secretsVerified` 및 GitOps 승인 상태를 바꾸지 않는다. |

## 호출 규격

토큰은 `openssl rand -base64 32`의 출력에서 마지막 줄바꿈을 뺀 표준 Base64 문자열이다. 검증값은 `printf '%s' "$TOKEN" | sha256sum` 출력 앞의 소문자 16진수 64자리다. 디코딩 전 문자열을 그대로 해시한다. 실제 생성은 별도 승인 이후 인프라팀이 담당한다. 모의 시험은 고정된 합성 바이트를 메모리에서만 처리한다. 토큰, 해시 원문, 인증 헤더를 로그·Git·증빙에 남기지 않는다.

| 발신 애플리케이션 헤더 | 조건 |
| --- | --- |
| `X-Internal-Service` | `infra` |
| `X-Internal-Token` | 발신 주체의 `MODUTA_INTERNAL_TOKEN` |
| `X-Request-ID` | [공통 필터](https://github.com/MoDuTa/backend/blob/ffdf86abfd0df041ff51145f16f02991e24ccef5/common/web/src/main/java/com/moduta/common/web/auth/TrustedRequestFilter.java#L33)의 `[A-Za-z0-9._:-]{1,80}` 형식에 맞는 추적 번호. 발신자는 누락·형식 오류를 거부한다. |

중앙 간 호출이므로 `X-Tenant-ID`는 보내지 않는다. 경로의 지자체와 작업 번호를 요청 대상과 대조한다. 기존 공통 필터는 잘못된 요청 번호를 대체할 수 있으므로 발신 단계에서 검사한다. 합성 전송 함수는 인증 실패와 허용 범위 밖의 호출을 HTTP 403 `TNT_CALLER_DENIED`로 처리한다. 매번 응답을 새로 확인하고 실패 시 과거 성공 결과를 재사용하지 않는다.

## 실행 주체와 통신 범위 제안

1. `infra-ops`의 `infra-deployer`를 중앙 업무 서비스와 분리하는 안이다. 실행 SA는 자동 토큰 마운트를 끄고 Secret 조회·목록·감시, VSO 인증 SA의 TokenRequest, Vault 직접 접근 권한을 받지 않는다. 승인된 발신 Secret의 지정 키만 주입한다. Pod 작성 권한과 SA 지정·Secret 참조 권한을 함께 통제해야 한다.
2. 기본 차단 후 승인된 인프라 Pod의 송신과 중앙 Tenant Pod의 수신에 TCP 8080만 허용하는 안이다. [내부 Service](../kubernetes/common/tenant/service.yaml)는 `tenant.central:8080`이다. NetworkPolicy는 네임스페이스·Pod 선택자와 포트로 통신 대상을 제한한다. HTTP 메서드·경로는 Tenant가 별도로 인가한다. 실제 CNI 적용과 DNS 조회 허용 범위도 확인한다.
3. [Kafka 업무 권한](tenant-topics.md)은 전용 계정과 별도 통신 승인을 사용한다. HTTP 토큰을 Kafka에 전달하지 않는다. 기존 배포 권한을 실행 SA에 복사하지 않는다. Git 반영 전 [지자체별 차단 기록과 승인·작업 잠금](tenant-checks.md)을 다시 확인한다.
4. `executionProposal`은 비활성 검토 자료다. 실제 리소스와 NetworkPolicy는 생성하지 않는다. VSO 공급 후보의 네임스페이스, 인증 SA, 대상 Secret은 기존대로 `lab-*` 입력만 받는다. 제안한 이름을 실제 렌더링에 사용하지 않는다.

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

1. [기존 교체 절차](vault-rotation.md)에 따라 합성 시험에서도 HEAD, 업무 잠금, 승인 유효 기간과 재사용 여부, Tenant 이미지·Pod UID, 공급 후보 지문, 양쪽의 기존 버전을 먼저 대조한다. 실환경에서는 발급과 변경 권한을 별도로 승인받는다.
2. 기존 호출자 키를 보존하고 검증 목록의 `infra.central`에만 신구 검증값을 함께 둔다. 목록의 KV 버전과 Secret 동기화 증빙을 대조한다. [공통 검증기](https://github.com/MoDuTa/backend/blob/ffdf86abfd0df041ff51145f16f02991e24ccef5/common/web/src/main/java/com/moduta/common/web/auth/InternalTokenVerifier.java)는 [기본 1분 주기](https://github.com/MoDuTa/backend/blob/ffdf86abfd0df041ff51145f16f02991e24ccef5/common/web/src/main/java/com/moduta/common/web/auth/InternalAuthProperties.java)로 디렉터리를 재읽는다. 빈 디렉터리 또는 손상된 파일은 이전 값을 유지할 수 있다. 단순 경과 시간으로 판정하지 않고 모든 Tenant Pod에서 재읽기 및 신구 인증 성공을 확인한다.
3. 발신 경로에서 허용한 한 키만 새 KV 버전으로 전환한다. Secret 갱신 후 실행 중인 프로세스가 새 환경변수를 받았는지 별도 확인한다. 자동 교체를 가정하지 않는다. 새 인증 성공과 구 버전 사용처 0건이 확인될 때까지 다음 단계로 넘어가지 않는다.
4. 공유 목록에서 해당 발신자의 구 검증값만 제거하고 새 버전 동기화, 모든 Tenant Pod 재읽기, 구 인증 거부와 신 인증 성공을 다시 확인한다. 구 자격 증명을 발급처에서도 회수한다. 복구 시 직전 정상·미폐기·미유출 값만 별도 재승인하고 새 버전으로 기록한다. 이전 목록 전체를 덮어쓰지 않는다.
5. 호출 주체 자체를 폐기할 때는 호출과 재기동을 차단하고 전용 TokenRequest, Vault 인증 역할과 읽기 권한, 유효 세션, VSO 공급자를 회수한다. 발신 Secret과 실행 중인 원문을 제거한 후 공유 목록의 해당 키만 제거한다. 다른 호출자 정상, 폐기된 호출 거부, 재동기화 후 미생성을 확인한다. 노출 사고는 즉시 차단·폐기를 우선한다.
