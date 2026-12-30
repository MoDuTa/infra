# Zipkin 분산 추적과 시험 증빙

[백엔드 #499](https://github.com/MoDuTa/backend/issues/499)의 [12월 30일 합의](https://github.com/MoDuTa/backend/issues/499#issuecomment-8203682569)를 따른다. 인프라팀은 수집·조회·격리와 증빙을 맡고 백엔드팀은 계측과 헤더 전파를 맡는다. Zipkin으로 한 요청 안에서 서비스별 지연과 오류 구간을 확인한다. [Prometheus·Grafana](monitoring-prometheus-grafana.md)는 별도 수동 승인 대상이며 외부 알림은 후속 작업이다.

## 배포 전제

[실행 리소스](../kubernetes/monitoring/zipkin/runtime/)는 monitoring에 zipkin 1개를 배치한다. 플랫폼 워커(`moduta.io/role=platform`)와 ClusterIP TCP 9411만 사용한다. 수집 주소는 `http://zipkin.monitoring.svc.cluster.local:9411/api/v2/spans`다. 외부 공개, PVC, IAM, Pod Identity, 별도 DB가 없다. 전용 SA와 Pod의 토큰 자동 마운트를 끄고 UID/GID 1000, RuntimeDefault, capability 전부 제거, 권한 상승 금지, 읽기 전용 루트와 메모리 /tmp 32Mi를 쓴다.

- [공식 3.6.1 릴리스](https://github.com/openzipkin/zipkin/releases/tag/3.6.1)와 [배포 이미지](https://hub.docker.com/r/openzipkin/zipkin)를 대조했다. `openzipkin/zipkin:3.6.1@sha256:d17e856dcbba7ffeefbbfc252f89ab78a4ab6faed47e646d46daad78f91b5ee2`는 Linux amd64·arm64 공통 인덱스다. 갱신 시 공식 안정판과 두 아키텍처 자식 digest, 사용자·시작 스크립트·저장 옵션을 대조한다. Deployment와 [시험 설정](../scripts/monitoring/settings.py)을 함께 갱신하고 아래 검사를 양쪽에서 반복한다.
- `STORAGE_TYPE=mem`이다. [Zipkin 3.6.1 기본값](https://github.com/openzipkin/zipkin/blob/3.6.1/zipkin-server/README.md#in-memory-storage)은 스팬 500,000개다. 모두타의 `MEM_MAX_SPANS=10000`은 **스팬 10,000개**다. 요청 하나가 스팬 여러 개를 만들 수 있다. 초과하면 오래된 Trace 단위로 함께 축출되므로 시험 도중에도 근거가 사라질 수 있다. 보관 시간과 RSS 상한을 보장하지 않는다.
- JAVA_OPTS 초기 128Mi·최대 512Mi를 지정한다. 로컬 PrintFlagsFinal에서 134217728·536870912바이트를 확인한다. 스레드·메타스페이스·직접 메모리·임시 파일까지 1Gi에 포함한다. OOM이면 JVM이 종료된다. 수집률·RSS·GC·누락을 감시하고 압박 시 증빙 확보 후 부하와 샘플링을 낮추거나 송신을 중단한다. 실측과 별도 승인 없이 힙이나 워커를 늘리지 않는다.
- 보관량 변경은 먼저 아래 격리 Docker 시험에서만 검토한다. 정상값 기동과 내보내기 → 별도 컨테이너에서 2개로 축소 → 스팬 2개짜리 첫 Trace와 후속 스팬을 차례로 넣어 축출 확인 → 정수가 아닌 값의 기동 실패 확인 → 원래 10000 설정으로 재기동하고 이전 기록 소실, 스팬 5개 보관과 백업 무결성을 확인한다. 실제 변경은 산정·배포 선언과 검사 기준을 함께 재승인하고 실패하면 기존 승인 SHA로 복원한다.
- /health로 시작(5초 × 36), 준비(5초 × 3), 생존(15초 × 4)을 본다. 로컬 SIGTERM 종료는 약 2.5초(143)였다. 실제 30초 유예 내 종료와 노드 프로브 경로는 별도 확인한다. Ready만으로 수집 성공을 판정하지 않는다.
- [플랫폼 예산](pod-capacity.md)은 기존 t3.large 1대에 CPU 1,600m, 메모리 6,656Mi, 29슬롯이다. Zipkin 요청 100m·512Mi, 한도 500m·1Gi를 추가한다. Controller·Vault·VSO 자원값은 기존 선언과 일치한다. Argo CD 3.6.7 namespace-install의 7개 주 컨테이너에는 자원값이 없고 Autoscaler는 추정값이다. #54의 Prometheus·Grafana 실제 선언은 아래 기본 15개에 이미 포함했다. 실제 requests와 DaemonSet·CNI·allocatable을 재확인한다.

| 플랫폼 상태 | Pod | 요청 m / Mi | 남는 m / Mi / 슬롯 |
| --- | ---: | ---: | ---: |
| Zipkin 제외 | 14 | 1350 / 3600 | 250 / 3056 / 15 |
| 정상 | 15 | 1450 / 4112 | 150 / 2544 / 14 |
| Controller 추가 | 16 | 1550 / 4312 | 50 / 2344 / 13 |
| Zipkin 중첩 가정 | 16 | 1550 / 4624 | 50 / 2032 / 13 |
| 동시 중첩 | 17 | 1650 / 4824 | −50 / 1832 / 12 |

기본 여유는 150m·2,544Mi·14슬롯, 상태 수집기 선택 시 100m·2,416Mi·13슬롯이다. 교체 작업을 분리하고 Recreate로 겹침을 줄인다. 단일 Pod가 내려가면 수집과 조회가 중단되며 메모리 기록이 사라진다. 수동 Pod 삭제·종료 지연 시에도 중첩을 감시한다. 중앙 단일 워커의 기존 CPU·메모리 부족은 별도로 해결해야 한다.

## 독립 GitOps와 복구

[업무 GitOps 검사 준비](../argocd/README.md#로컬-검사) 후 깨끗한 신뢰 사본에서 실행한다. Docker는 로컬 Unix 소켓만 사용한다.

```bash
./scripts/check-gitops.sh
python3 scripts/gitops/capacity.py
python3 -B -m unittest discover -s scripts/monitoring -p 'test_*.py' -v
python3 -B scripts/monitoring/smoke.py --commit "$(git rev-parse HEAD)"
```

1. 플랫폼 담당자가 [검토본](../kubernetes/monitoring/zipkin/review/)과 권한을 독립 검토한다. 아래 CNI 조건과 Namespace 소유권을 확인한다. 승인 후 Namespace와 moduta-zipkin AppProject를 별도 준비한다. 업무 앱 27개, DB 25개, Flyway·최초 기동·FULL과 승인 JSON을 변경하지 않는다.
2. 공식 origin과 최신 origin/main을 확인하고 승인 기록의 40자리 커밋으로 고정한 별도 검토 사본에서 `python3 scripts/gitops/zipkin.py "$APPROVED_MAIN_SHA"` 출력을 대조한다. main 이력 포함과 경로 일치 검사는 사람의 승인을 대체할 수 없다. 원본 .in은 등록하지 않는다. 프로젝트가 제한하는 저장소·클러스터·monitoring·네 종류 리소스 외에 Application의 SHA와 runtime 경로도 별도 심사하고 수정 권한을 제한한다.
3. 승인 후에만 수동 등록하고 정책 집행을 먼저 확인한 뒤 수동 Sync한다. 자동 동기화·prune·self-heal·강제 교체·삭제를 사용하지 않는다. 렌더링 차이, 실제 imageID, Ready 1개, EndpointSlice, health를 확인한다. 합성 왕복에는 별도 승인이 필요하다.
4. 변경 전 증빙을 저장하고 송신을 끈다. 설정 불일치면 Sync를 보류한다. Pending, 이미지 오류, OOM, 300초 진행 기한 초과나 수집 실패 시 추가 교체를 멈추고 이벤트·배치 여유·옵션·정책을 확인한다. 이전 승인 SHA의 검토 사본에서 같은 검사를 다시 수행하고 승인 후 Application을 해당 SHA로 돌려 수동 Sync한다. 신규 설치에 복구점이 없으면 비활성 상태에서 수정·재승인을 받는다. 복구 후 health와 증빙을 재검증하고 합성 시험 승인 시 왕복도 확인해 송신 재개를 결정한다. 이전 추적은 내보낸 파일에서만 확인한다.

## 지역 승인과 상시 정책

[기존 #549](https://github.com/MoDuTa/backend/pull/549)는 지역 이름을 열거했다. [#569](https://github.com/MoDuTa/backend/issues/569)와 [#598 협의](https://github.com/MoDuTa/backend/pull/598#pullrequestreview-6555363496)에 따라 [수신 정책](../kubernetes/monitoring/zipkin/runtime/networkpolicy.yaml)의 각 peer에서 아래 두 조건을 **동시에** 확인한다. 배포 전 #598 최종 병합본의 설계 7.7·7.9와 결정 기록을 다시 대조한다.

| Namespace 조건 | Pod의 `app.kubernetes.io/name` |
| --- | --- |
| `kubernetes.io/metadata.name=central` | account, billing, gateway, mileage, notification, payment, policy, rental, settlement, simulator, statistics, tenant |
| `moduta.io/scope=region` | bike, field-ops, integration, prediction, rental, report, station |

대상은 monitoring의 zipkin Pod, TCP 9411 전용이다. 송신은 전부 차단한다. 관리자 웹, AI 추론, 외부 단말과 일반 시험 Pod를 제외한다. 기존 업무 송신은 바꾸지 않는다. 발신 측 격리 시 DNS와 9411 외에도 내부 API·DB·Redis·Kafka·Vault 통신을 재검증한다.

### 인프라팀 승인 절차

`moduta.io/scope=region`은 중앙·지역 공통 정책에도 쓰인다. **추적 여부와 무관하게 생성 시 항상 부여한다.** 정책은 잘못 라벨링한 다른 Namespace도 신뢰할 수 있다. 중앙에 붙이면 지역 서비스도 열리므로 라벨을 승인 근거로 삼지 않는다.

1. 지자체 승인서와 [GitOps 지역 목록](../scripts/gitops/regions.py)의 역할·세 자리 번호를 별도 대조한다. 현재 서울 001, 대전 002다. 등록 시 한 쌍을 검토 PR로 추가하고 라우팅·노드·Vault·이미지·용량·모니터링 승인도 각각 확인한다. Zipkin 정책과 증빙 코드의 지역 열거는 고칠 필요가 없다. 지역 등록만으로 서비스 배포를 허용하지 않는다.
2. 인프라 Namespace 담당자가 `python3 scripts/gitops/regions.py render`의 생성 검토본을 확인한다. 기존 Namespace는 재생성하지 않는다. 아래 검사에서 누락·오지정이면 업무 기동과 유입을 보류하고 실제 이름·UID·소유권을 확인한 뒤 해당 라벨 차이만 별도 승인해 보완한다. 생성 전 기존 전체 목록과 후보의 이름 충돌을 확인한다.
3. 승인된 운영자가 별도 절차로 확보한 동일 클러스터의 **필터 없는 전체** `/api/v1/namespaces` 단일 응답을 입력한다. 생성 직후와 서비스 준비 전, 권한·라벨 변경 후, 복구 때마다 새로 확인한다. `python3 scripts/gitops/regions.py check < "$NAMESPACE_LIST"`는 클러스터에 연결하지 않는다. Name 라벨, Active, 삭제 중 여부, 중복, 미승인 라벨과 페이지 잔여를 검사한다. 조회 실패·부분 목록·시점 불명은 보류한다. 파일만으로 필터링·위변조나 최신성을 증명할 수 없어 출처·클러스터·수집 시각을 별도로 검토한다.
4. 전체 목록 읽기와 변경 권한을 분리한다. 기존 플랫폼 관리자가 승인 시간에만 생성하고 변경 권한은 승인 이름의 patch로 한정한다. RBAC만으로 필드별 제한이 안 되므로 입장 정책과 감사 기록으로 보호한다. 업무 SA·Argo CD에 클러스터 권한을 추가하지 않는다. 업무 Pod 라벨과 임시 시험 라벨의 생성 권한도 통제한다.
5. 일시 중단에는 공통 라벨을 임의 제거하지 않는다. 철거 시 유입 중지·처리 종료와 지역 자원 회수를 확인한 뒤 공통 통신 의존성을 검토한다. Namespace 및 라벨 회수와 승인 목록 변경을 같은 점검 창에 맞춘다. 잔존 라벨과 기존 연결을 재확인한다. 복구 시 재승인 후 새 UID·라벨·정책·Vault 공급·지역 격리를 확인하고 유입을 재개한다.

## 네트워크와 2027년 1월 6일 시험

- [EKS 선언](../terraform/modules/eks/addons.tf)에 enableNetworkPolicy가 명시되지 않았다. 승인 후 [VPC CNI 요구사항](https://docs.aws.amazon.com/eks/latest/userguide/cni-network-policy-configure.html)에 맞춰 애드온 버전, Linux EC2 커널·기본 인터페이스, 에이전트·정책 엔드포인트와 로그를 확인한다. 미집행이면 개방을 중단하고 클러스터 전역 변경을 별도로 심사한다. 표준 모드는 초기 허용 구간이 있고 strict는 CoreDNS 등 기존 통신을 막을 수 있다.
- [정책은 합산](https://kubernetes.io/docs/concepts/services-networking/network-policies/)된다. 다른 허용 규칙, 노드·hostNetwork 경로, 라벨 위조를 확인하고 Namespace·워크로드 생성과 라벨 변경을 RBAC·입장 정책으로 제한한다. 동일 포트에서 수집 POST와 조회 API·UI를 분리할 수 없다. 허용된 발신자도 조회할 수 있어 추가 분리가 필요하면 인증 프록시 등 별도 통제 전까지 보류한다.
- AWS 승인 전에는 아래 렌더링과 모의 검사만 한다. 각 Namespace마다 고유한 12자리 소문자 16진 run을 사용한다.

```bash
ns=central
run=$(python3 -c 'import secrets; print(secrets.token_hex(6))')
python3 scripts/monitoring/network_check.py "$ns" "$run"
python3 scripts/monitoring/network_check.py "$ns" "$run" --program
python3 scripts/monitoring/network_check.py "$ns" "$run" --cleanup-targets
```

1. 1월 6일에는 백엔드 추적을 끄고 `central`, `region-001`, `region-002`를 한 곳씩 검증한다. 기존 정책·업무 Ready·Service 선택자와 EndpointSlice를 기록한다. CNI 집행과 수집기 준비를 확인한다. 같은 리소스 이름 또는 run 라벨이 이미 있으면 중단하고 새 run을 발급한다. 기존 자원을 갱신하지 않는다.
2. 별도 승인 후 전용 라벨만 가진 임시 Deployment 두 개를 생성하고 UID를 기록한다. 업무 Endpoint에 편입되지 않고 둘 다 9411에 접근하지 못해야 한다. 추가 정책은 해당 Namespace 이름과 지역이면 필수 scope까지 확인하고 이 run의 allowed Pod만 선택한다. 적용 전후 정책 합집합과 CNI 반영 시각을 확인한다.
3. 두 Pod에 `--program` 출력을 표준 입력으로 전달한다. DNS 성공, 두 Pod의 TCP 9412 실패, denied의 9411 실패와 allowed의 `GET http://zipkin.monitoring.svc.cluster.local:9411/health` 연결·HTTP 200·JSON `status=UP`을 함께 기록한다. 오류·리디렉션·비정상 본문은 실패다. 9412는 Service 포트 부재만으로도 실패할 수 있다. 단순 거부·시간 초과로 차단을 단정하지 말고 양성 대조·DNS·CNI 정책 로그·실제 대상 상태를 함께 확인한다.
4. 기본 시험은 span을 생성하지 않는다. 별도 승인한 합성 시험에만 `--program` 대신 `--synthetic-program`을 사용한다. allowed에서만 health 후 `POST /api/v2/spans` 202와 동일 Trace의 필드 전체를 재조회해 대조한다. 임시 허용 시험과 상시 정책의 실제 업무 Pod 전파 시험은 서로 다른 기록으로 남긴다.
5. 시작 전에 중단·실패 시에도 회수할 담당자와 기한을 정한다. `--cleanup-targets` 순서대로 생성 기록과 UID가 일치하는 자원만 회수한다. 추가 정책부터 거두고 두 Pod의 새 연결 차단을 대조한 뒤 Deployment 및 종속 RS·Pod 소멸, 기존 정책·Service·EndpointSlice·업무 Ready 복귀를 확인한다. 900초 sleep 후에도 재시작하므로 자동 정리에 기대지 않는다. 첫 배포 후 추적 적용 이미지의 다음 배포일을 협의한다.

## 백엔드 확인과 1월 13일 이후 시험

**배포 기본값은 비활성이다.** #549와 #598은 문서다. 아래는 2027년 계획이며 구현 완료나 실환경 시험 통과를 뜻하지 않는다.

| 일정 | 담당 및 확인 기준 |
| --- | --- |
| 1/4 | 인프라·백엔드가 main 반영과 이미지 발행 일정·전제 조건을 확인한다. |
| 1/6 | 인프라팀이 공통 네트워크 문서의 TCP 9411과 지역 승인 목록을 대조하고 위 연결 시험만 진행한다. |
| 1/7까지 | 최규성님이 공통 추적 구현, 개인정보·쿼리·예외 제거, 활성화·주소·비율 변수명과 중앙/지역 태그를 확정한다. |
| 1/12 동결 전 | 문한일님이 Gateway 최초 추적 전 외부 헤더 차단과 Account 세션 호출 계측을 반영한다. |
| 1/13부터 | 양쪽 구현 병합과 승인된 이미지 확인 후 아래 HTTP·Kafka·장애 시험을 진행한다. |
| 1/19~20 | 비활성 기준과 추출 비율별 성능 및 누락을 비교한다. |

활성화 전 공통 모듈 병합, Account 검색 쿼리와 DB 중복 오류의 error 태그 등 개인정보·예외 미기록 시험 통과, Gateway 구현 병합을 각각 확인한다. 두 변경을 포함한 실제 배포 이미지의 소스 SHA·digest와 실행 imageID를 대조한다. 공통 모듈에서 확정한 변수와 배포 환경의 별도 승인을 모두 확인한 뒤에만 활성화를 검토한다. 미확정 변수는 업무 Deployment에 주입하지 않는다.

- **HTTP** — Gateway는 최초 추적 생성과 샘플링 결정 전에 외부 `traceparent`, `tracestate`, `b3`, `x-b3-*`, `baggage`를 무시하고 제거한다. Simulator 요청도 같다. 강제 추출 시도가 기록되거나 전달되지 않는지, 내부 호출은 Gateway의 결정과 정상 헤더를 유지하는지 확인한다. Gateway → Account 세션, Gateway → Payment → Mileage·Simulator, Gateway → Rental·Station에서 동일 Trace, 부모 관계, WebClient 계측과 중앙·지역 구분을 검증한다.
- **Kafka** — 발행 서비스가 샘플링을 정한다. KafkaTemplate·리스너(Station 사용자 지정 포함)에서 Kafka 헤더로 Producer → Consumer, 재시도·실패 토픽·재처리까지 전파를 확인한다. 봉투·payload·Outbox 테이블과 DB 스키마는 유지한다. 반납 이벤트 재소비 후에도 적립은 1회여야 한다. 비동기 발행으로 끊긴 추적은 requestId·eventId·outboxEventId·businessId와 처리 시각으로 제한된 기존 로그에서 대조한다. 서로 다른 Trace를 합치지 않는다.
- **장애** — 중단·지연·전송 실패·수집기 재기동·유입 급증·보관량 도달을 각각 재현한다. 추적 누락과 업무 실패를 분리해 기록한다. 제한된 큐와 타임아웃, 요청 성공·지연, Kafka 소비 오프셋·재처리·원장, Outbox 미발행 해소와 중복 방지를 정상 대조군과 확인한다. 업무 영향이 생기면 송신을 끄고 근거를 보존한다.
- **성능** — 기능 100%, 통합 10%, 부하 1~5%로 시작한다. HTTP와 Kafka 각각 동일한 이미지·부하·시간·워밍업과 동일 비율의 표본끼리만 묶는다. 추적 비활성 대조군과 비율별 처리량, 서비스별 P95·P99, 오류율, CPU·크레딧·메모리·GC, 전송 지연과 추출 대상으로 선택된 span 대비 누락률을 비교한다. 상태 확인과 주기 작업 제외, 발행기 계측은 별도로 대조한다.

## 시험별 증빙

운영자는 권한과 컨텍스트 확인 후 승인된 환경에서만 `kubectl -n monitoring port-forward --address 127.0.0.1 svc/zipkin 19411:9411`을 사용하고 종료 즉시 닫는다. 포워딩은 수신 정책 시험을 대신할 수 없다. 다음은 [API v2](https://zipkin.io/zipkin-api/) 조회 예시다. 시험 Git SHA 40자리와 배포 SHA 40자리 또는 이미지 digest 64자리(접두사 제외), 실제 적용한 비율을 기록한다.

```bash
umask 077
out=$(mktemp -d /private/tmp/moduta-evidence.XXXXXXXX)
python3 scripts/monitoring/export_zipkin.py --url http://127.0.0.1:19411 \
  --test INT-013 --commit "$GIT_SHA" --version "$VERSION" --sampling 10 \
  --out "$out" --trace "$TRACE_ID"
```

- 전용 0700 디렉터리를 사용한다. 시험 번호는 SYN·NET·INT·LOAD 뒤에 하이픈과 숫자 3~6자리다. 단건은 0이 아닌 소문자 16진 16·32자리다. 기간은 단건 옵션을 `--start "$START_MS" --end "$END_MS" --service rental --limit 50`으로 바꾼다. Unix 밀리초 기준 최대 하루, 서비스 생략 가능, 최대 100건이다. 직접 기동한 로컬 기본 주소는 http://127.0.0.1:9411 이다. 리디렉션 금지, 소켓 8초·전체 10초, 응답 2MiB 이하다.
- 종료 0은 조회분 저장, 3은 상한 도달·표본 추출 또는 독립 기대 수 불일치, 2는 실패다. 0도 전체 모집단을 보장하지 않는다. 별도 시험 원장의 해당 조회 범위 기대 스팬 수를 알면 `--expected-spans`를 함께 준다. 부모 누락이나 순환은 실패하고 말단 누락은 기대 수와의 차이로 감지한다. 같은 수의 다른 결과까지 증명하지는 못한다. 상한 도달 시 시간을 나눠 ID를 대조한다. 빈 결과·404는 샘플링, 지연, 보존량과 발행 로그를 확인한다. 통신·JSON·필드·부모 누락·저장 오류는 원인을 분리해 재시험한다. 없는 span을 복원하지 않는다.
- 서비스·연산·태그를 허용 목록으로 제한한다. 인증 헤더, Cookie, 키·토큰, 로그인 ID, 이름·연락처, URL·쿼리, SQL·예외 원문, 자유 annotation 등 미승인 데이터는 저장·로깅하지 않는다. 정상 계측이라도 허용되지 않은 필드는 보류하고 송신 측 정제와 계약을 재검토한다. `moduta.region`은 합성 시험용이다. central과 승인 지역만 허용한다. 중앙과 지역 양쪽에 있는 Rental은 근거가 없으면 unknown이다. tenantId·호출 대상·서비스명으로 추정하지 않는다. 합성 서비스명과 태그가 충돌하면 거부한다. 실제 태그 계약은 백엔드와 재확인한다.

### 보관과 공유 경계

- **내부 대조 전용** — 저장소 밖 새 하위 폴더에서 식별자가 있는 `traces.json`, `metadata.json`, `summary.md`와 집계 파일의 `SHA256SUMS`를 `shasum -a 256 -c SHA256SUMS`로 확인한다. 파일은 0600이며 경로 별칭과 기존 파일 덮어쓰기를 거부한다. KST·버전·조건·부모 관계·오류와 예상 건수를 원장과 대조한다. 병렬 span 소요시간 합과 전체 지연을 구분한다. 승인된 비식별 시험에 한해 로컬 UI에서 같은 ID를 열고 개인정보·브라우저 사용자 정보가 없을 때만 시험번호-경로-TraceID.png로 별도 저장한다. 화면도 별도 체크섬에 포함한다.
- **검토 후 공유 후보** — `aggregate.md`만 분리한다. 시험 종류·비율·누락 판정, 서비스·지역별 스팬 수, 누적 지연과 오류 수만 기록한다. 원본·화면·내부 요약·해시는 공유 대상에서 제외한다. 소수 집단 재식별 위험과 미승인 값 유무를 사람이 검토하기 전에는 전달하지 않는다. GitHub, Actions 로그·Artifact, PR 본문·댓글에 자동 게시하지 않는다.
- 매 시험 직후, 재기동·교체 전, 워커 종료 전, 환경 전체 정리 전에 접근 제한된 저장소 밖으로 이관하고 복사본 해시를 재확인한다. 실패·누락을 담당자에게 즉시 보고하고 미확보 범위를 남긴다. 유료 자원을 임의 연장하지 않고 승인된 종료 시각에 정리한다.
