# Gateway 지역 설정과 철거 검증

인프라 19차의 적용 범위는 GitOps 입력 검사, 로컬 렌더링과 모의 인계다. **실제 배포와 철거 승인은 비활성 상태**다. 실환경에서 [Gateway 설정](https://github.com/MoDuTa/backend/issues/152#issuecomment-8170031497)을 읽고 각 요청을 처리한 사실까지 확인해야 한다.

## 경로를 정하는 기준

[저장소의 초기 파일](../kubernetes/common/gateway/routes.yaml)은 `{}`다. Gateway 이미지와 배포 이력이 없는 단계에서만 허용한다. [생성기](../scripts/gitops/manifests.py)는 승인한 각 번호의 상태를 정렬해 아래처럼 기록한다. 예시는 격리 시험에서 서울만 차단한 순간이다.

```yaml
moduta:
  gateway:
    regions:
      "001": BLOCKED
      "002": ACTIVE
```

| 확인 항목 | 이전 방식 | 변경 후 |
| --- | --- | --- |
| 주소와 전환 | 번호마다 `addresses`와 `history` 주소를 조합 | 인프라가 상태를 제공하고 Gateway가 서비스 주소를 생성한다. |
| 출시 단위 | 주소 묶음을 교체 | `route:001`처럼 한 번호의 승인된 상태만 바꾼다. 이미지 변경과 다른 지역의 상태 변경은 분리한다. |
| 원복 | 이전 조회처 대조 | 승인한 번호와 직전 이력, 적용 ConfigMap과 교체 순서, 정상 지역과 철거 번호의 보존을 함께 대조한다. |
| 증빙 | 정상 시민의 중앙 200을 기준으로 확인 | 실제 인수 상태와 현재 조회 가능 여부, 다섯 가지 모의 유형의 기대 응답, 두 Pod의 요청 6건과 실제 하위 처리 결과를 대조한다. |

번호는 앞자리 0을 보존한 ASCII 세 자리 문자열이다. [Gateway의 번호 검사](https://github.com/MoDuTa/backend/blob/a6c567666926643e055b50d196b8122a31cadf8a/gateway/src/main/java/com/moduta/gateway/route/Destinations.java#L25-L43)에 따라 `000`은 잘못된 번호다. 정수 키, 중복 키, 누락, 빈 설정, 미승인 번호, 알 수 없는 필드·상태와 구형 주소 혼용은 배포할 수 없다. 현재 승인 대상은 서울 `001`, 대전 `002`다. 새 번호에는 서비스 목록·지역 overlay·구독·권한·용량 심사가 선행된다.

### 요청과 상태 전환

인증·인가와 요청 형식 검사를 통과한 요청이 기준이다. ALB는 `/api`를 유지해 `central/gateway:8080`으로 전달한다. Gateway가 맨 앞의 `/api`를 한 번 제거한다.

| 상태 | 지역 업무와 RT-GWY-06 | 중앙 이력 RT-GWY-14·15·16 | 전환 기준 |
| --- | --- | --- | --- |
| `ACTIVE` | 번호에 해당하는 지역 서비스로 전달 | 중앙 Rental로 전달 | 정상 등록 후 잔여 업무와 마감 처리가 끝날 때까지 유지한다. |
| `BLOCKED` | 410, 지역 전달 0건 | 중앙 Rental로 전달 | 보존·정산·대조, 인수 검증과 전환을 마쳤거나 미배포 예외가 독립 입증돼야 한다. |
| `REMOVED` | 410, 지역 전달 0건 | 중앙 Rental로 전달 | 승인한 작업의 철거 완료 확인 후 번호를 영구 보존한다. 삭제·재활성화하지 않는다. |
| 미등록 | 404 | 404 | 임의로 주소를 생성하지 않는다. |

앱이 지역 상세 410을 받으면 이전 번호의 중앙 상세를 **별도 요청**한다. Gateway는 자동 재전송이나 리다이렉트를 하지 않는다. 중앙 전달 이후의 응답은 Rental의 실제 전환 여부와 조회 권한에 달려 있다. [전환 중 중앙 409 처리](deployment-decision.md#검증-실패와-조회-전환-원복)를 따른다.

## 승인에서 철거 완료까지

1. 지역 원본과 전용 스키마를 유지한다. 종료 후 잔여 업무를 처리하고 마감 대조를 완료한다. 지역 Rental은 상세 보존·인수 검증·조회 전환을 순서대로 진행한다. Tenant가 [중앙 Rental 조회](https://github.com/MoDuTa/backend/issues/419)로 독립 대조한다. 첫 기동부터 지역 미배포가 확정된 예외는 아래 별도 기준을 적용한다.
2. [배포 절차](../argocd/README.md#gateway-경로-configmap-보존)에 따라 승인한 상태와 대상 번호, 이전 두 Pod UID·적용 버전, 변경 전후 렌더링을 대조한다. 생성된 `gateway-routes-<hash>`의 `routes.yaml`과 Pod 템플릿의 참조가 일치해야 한다. 이전 해시는 보존하며 `IgnoreExtraneous`를 해당 생성기 밖으로 확대하지 않는다.
3. 두 복제본의 `maxUnavailable=0`, `maxSurge=1`을 유지한다. 기존 정상 Pod를 유지하면서 첫 신규 Pod의 준비·응답·설정을 확인한 뒤 다음 교체를 확인한다. Argo CD 전체 동기화와 현재 ReplicaSet, 실제 서비스 중인 두 UID, 설정 버전과 이전 Pod 이탈까지 대조한다. 부분 적용·정체·혼합 버전은 보류한다. 가용성 옵션만으로 업무 검사가 끝났다고 가정하지 않는다.
4. `infra-ops`의 독립 관측자가 제공한 Pod UID와 개별 주소를 [검증 Job](tenant-evidence.md)의 JSON에 대조한다. 각 Pod에서 서울 지역 410·전달 0건, 별도 서울 중앙 요청, 대전 지역 200을 확인한다. 요청 번호별 중앙·대전 Rental 처리 기록과 지역 데이터 혼입 여부가 필요하다. Service를 두 번 호출한 결과는 사용할 수 없다.
5. 인프라 담당자가 [독립 증빙](tenant-checks.md#gateway-확인-순서)을 확인한다. `infra-deployer`가 EV-INF-04 발행 조건을 판정한다. Tenant의 철거 요청을 접수하면 해당 지역 재배포와 지연된 동기화를 차단한다. 실제 삭제 직전 최신 API-TNT-34와 현재 관측·인수 근거·쓰기 잠금을 다시 대조한다.
6. 승인한 지역 자원과 전용 스키마만 철거 대상이다. 승인한 `BLOCKED` 두 UID와 철거 완료 기록을 먼저 대조하고 이후 `REMOVED`를 적용한다. 다른 서비스의 이미지 복구로도 이 번호를 되살릴 수 없다. 서비스별 중앙 소비자 7종의 [구독 승인](../argocd/README.md#중앙-소비자-구독-승인)은 경로와 분리한다. 차단 시 일괄 해제하지 않으며 철거 이후 이전 이미지에도 철거한 번호를 다시 구독시키지 않는다.

`infra-deployer`와 `infra-gateway-verifier`는 서로 다른 ServiceAccount와 각 이름의 `app.kubernetes.io/name` 라벨을 사용한다. 두 주체 모두 DNS 53/UDP·TCP가 필요하다. 전자는 Tenant 8080/TCP와 Kafka 9092/TCP, 후자는 개별 Gateway Pod 8080/TCP까지만 허용하는 [로컬 권한 계약](vault-infra.md)이다. 검증 Job에는 Kafka 발행 권한이 없다. 클러스터 조회, 증빙 저장·수집 및 접근 권한은 별도 승인 대상이다.

## 검증 유형과 실패 시 판단

아래 중앙 결과는 두 Pod가 각각 요청하고 중앙 Rental에서 처리한 기록까지 확인해야 유효하다. [세 권한의 조회와 건수 조건](tenant-checks.md#철거-유형과-중앙-rental의-독립-검증)도 함께 적용한다.

| 유형 | 독립 관측 | 중앙 상세 | `verifyRound` | `deploymentEvidenceId` |
| --- | --- | --- | --- | --- |
| `WITH_HISTORY` | 정상 조회 가능한 동일 시민과 동일 이력 | 200, 코드 `null` | 실제 차수 | `null` |
| `ZERO_HISTORY` | 배포 이력 있음, 원본·인수 각 0건, 권한별 빈 결과 확인 | 404 `RNT_RIDE_NOT_FOUND` | 실제 차수 | `null` |
| `WITHDRAWN_ONLY` | 원본·인수 각 1건 이상, 전부 탈퇴, 시민 0건, 두 관리자 각각 실제 조회 성공 | 404 `RNT_RIDE_NOT_FOUND` | 실제 차수 | `null` |
| `EXPIRED_ONLY` (모의) | 원본과 인수 건수가 같고 1건 이상, 누락·불일치 0건, 회원 연결 유지, 시민 조회 기간 경과, 두 관리자의 실제 조회 성공 | 404 `RNT_RIDE_NOT_FOUND` | 기존 유효 차수 | `null` |
| `NEVER_DEPLOYED` | 등록 취소 확정, 모든 작업과 자원·데이터·실행 이력의 부재를 독립 확인 | 409 `RNT_DETAIL_NOT_SWITCHED` | 명시적 `null` | 필수 |

등록 취소 시 일부 자원 생성, 미확인 작업 또는 EV-RNT-13 이력이 있으면 미배포 예외를 보류한다. 확인되지 않은 자원을 삭제하지 않는다. 기록 없음 응답만으로 0건·미배포를 판정하지 않는다. 미배포는 API-RNT-52~54 수행 이력을 만들지 않는다.

### 철거 대기 중 중앙 경로 복구

[대기 작업 대조](../scripts/gitops/waiting.py)는 독립 승인자가 제공한 모의 입력을 사용한다. EV-TNT-06의 기존 작업을 취소하거나 철거 목록에서 지우지 않는다.

1. 전체 탈퇴가 독립 확인되면 기존 증빙을 무효화하고 EV-INF-05 전달을 확인한다. 동일 지자체·종료 건·증빙·차수와 유일한 철거 작업의 `WAITING` 상태를 대조한다. 실행 중인 작업, 중단 기록, 삭제 개시, 통지 미확인이 있으면 보류한다.
2. `waiting_pin`으로 대조한 대상과 독립 승인 기록의 HEAD, 설정 해시, 원 관측과 판정, 작업 번호, epoch, 유효 기간을 비교한다. `bind_waiting`으로 현재 쓰기 잠금에 승인 해시를 고정한다. 승인 후에도 변경 적용과 판정 시 다시 대조한다. 승인 파일만 바꾼 커밋도 HEAD가 달라지므로 실행 파일과 설정이 그대로인지 대조하고 해당 변경량과 새 HEAD에 맞춰 다시 승인한다. 지역 이미지·신규 배포·다른 지자체·철거된 경로는 허용하지 않는다.
3. 중앙 Gateway의 한 번호만 `BLOCKED → ACTIVE`로 복구한다. 두 Pod에서 각각 지역 Rental의 실제 처리와 예상 404, 타 지역의 200 및 데이터 격리를 확인한다. 두 관측 확인 후 기존 차수와 전환을 무효화한다.
4. 새 인수 검증과 전환이 끝나면 별도 승인을 받아 `ACTIVE → BLOCKED`를 적용한다. 이전 승인을 재사용할 수 없다. 두 Pod를 다시 확인한 뒤 새 증빙 발급과 기존 작업의 명시적 재승인을 거친다. 실제 삭제 직전에는 API-TNT-34를 새로 조회하고 응답 후 시각의 쓰기 잠금을 대조한다.

### 재검증과 재승인

- 설정 변경·원복·Pod 교체·검증 시민 탈퇴가 확인되면 해당 증빙을 즉시 차단한다. [EV-INF-05](tenant-topics.md)의 무효화는 같은 차수의 다른 증빙에 전파하지 않는다. 통지 실패와 뒤늦은 EV-INF-04로도 기존 증빙이 살아나지 않는다. 관측 결과와 통지 원본을 보존한다.
- Tenant는 Gateway 검증·재검증 전과 철거 승인 직전에 `hasLinkedRides`와 `hasViewableRides`를 조회한다. 기존 검증의 `checkedCount`만으로 현재 상태를 판정하지 않는다. 다른 시민의 조회 가능 이력과 유효한 전환이 있으면 같은 차수와 `BLOCKED`를 유지하고 새 시민으로 양쪽 Pod를 다시 검증한다. 대체 시민도 탈퇴하면 복구 시작·새 증빙 확정 전까지만 더 최근의 독립 대조를 받아 이전 판단과 함께 보존한다.
- [전체 탈퇴가 별도로 확인](https://github.com/MoDuTa/backend/issues/152#issuecomment-8175145898)되면 두 Pod를 순차적으로 `ACTIVE`로 복구한다. 각 지역 Rental의 실제 처리와 예상 404, 타 지역 200과 혼입 없음이 필요하다. 하나라도 불명확하면 중앙 전환을 유지한다. 양쪽 확인 후에만 기존 차수·전환을 무효화하고 새 차수로 인수 검증·전환한 뒤 `WITHDRAWN_ONLY`로 다시 차단·검증한다.
- 회원 연결은 남아 있지만 [1년이 지나 모두 조회 불가](https://github.com/MoDuTa/backend/issues/375#issuecomment-8175511566)라면 철거를 보류한다. 기간 경과만으로 원복하지 않는다. [Rental의 제안](https://github.com/MoDuTa/backend/issues/375#issuecomment-8176049458)에 따라 로컬에서는 `HISTORY_ACCESS_CHANGED`로 기존 증빙만 무효화하고 유효한 같은 차수에서 `EXPIRED_ONLY`로 양쪽 Pod를 재검증한다. 신규 유형과 전달 API의 공통 명세 채택 전에는 운영 승인에 사용하지 않는다.
- 기존 철거 작업은 같은 `jobId`의 `WAITING`을 유지한다. 새 증빙·통지 확인·Tenant의 명시적 재승인·새 GET 순서다. EV-TNT-06을 재발급하지 않는다. [미승인 사유 6종](tenant-checks.md#철거-미승인과-재조회)과 식별자 불일치를 확인한다. 3초 제한과 요청 내 자동 재시도 0회를 적용한다. 403은 인증 복구 후 다시 조회하고 통신 장애·5xx·시간 초과는 보류한다.

두 번째 Gateway 교체가 실패하면 [정상 Pod 한 대 유지 조건](../argocd/README.md#두-번째-gateway-pod가-멈춘-경우)을 적용한다. 철거 후 `REMOVED`의 최종 확인이 실패하면 경로를 계속 차단하고 [동일 설정 재검증 절차](../argocd/README.md#철거-완료-상태-재검증)를 따른다.

## 실환경 인계

[백엔드 설정](https://github.com/MoDuTa/backend/blob/a6c567666926643e055b50d196b8122a31cadf8a/gateway/src/main/resources/application.yaml)은 아직 `classpath:routes.yaml`을 가져온다. 읽기 전용 마운트 `/etc/moduta/routes/routes.yaml`의 실제 로딩·우선순위와 두 Pod별 응답을 확인하기 전에는 `routesConfirmed`를 승인하지 않는다. 백엔드 로컬 포트 대체 경로로 외부 파일 로딩을 입증할 수 없다.

| 2027년 목표 | 담당과 선행 확인 |
| --- | --- |
| 1월 4일·6일 | 백엔드 첫 main 반영과 API 준비 여부를 확인한다. Gateway 담당자와 외부 파일 연동을 확인한다. |
| 1월 7~8일 | 지역 격리와 인증·접근 경로를 로컬 사전 점검한다. |
| 1월 12일 | 코드 동결 전 명세와 구현, Tenant의 독립 조회·승인·보류 규격을 다시 대조한다. |
| 1월 13~14일 | Account가 [시민 계정](https://github.com/MoDuTa/backend/issues/307)을 준비한다. Rental은 [서울·대전 각 1건](https://github.com/MoDuTa/backend/issues/305)의 정상 반납과 요금 확정을 준비하고 Tenant와 기록 없음 응답도 확인한다. |
| 1월 15일 | 정리 완료 반영·인수 검증·조회 전환 후 인프라가 두 UID를 개별 검증한다. [비밀값·Kafka 준비](https://github.com/MoDuTa/backend/issues/89)와 [선행 작업](https://github.com/MoDuTa/backend/issues/180)과 담당자 준비 여부를 당일 재확인한다. |

검증과 재시험이 끝날 때까지 같은 시민 세션을 유지한다. 승인된 단기 Access Token만 사용하고 비밀번호·Refresh Token·인증 원문을 Job이나 Git에 남기지 않는다. 서울 종료·철거 시험은 **로컬 격리 환경**에서 대전을 정상 운영하며 수행한다. 공용 AWS는 서울·대전 모두 정상 운영을 유지한다. 실제 철거 시험은 별도 승인으로 신규 발급된 시험 지자체에서만 진행한다.

[GitOps 검사](../scripts/check-gitops.sh)는 실제 Kustomize·Helm 렌더링 및 스키마 대조와 [임시 Git 연속 시험](../scripts/gitops/test_sequences.py), [철거 연속 시험](../scripts/gitops/test_tenant_revalidation.py)을 수행한다. 기존 주소 fixture를 상태로 바꿨고 철거 완료 영수증을 차단 시점의 두 UID에 연결했다. Pod·시민·서비스 응답·운영자 확인·발행은 합성 자료다. 실제 수집, 전송 경로, 저장소 원자성, 장애 시 복구와 삭제 직전 상태 변경 차단은 운영 연동에서 별도로 실측한다.
