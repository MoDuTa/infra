# Zipkin 분산 추적과 시험 증빙

[백엔드 #499](https://github.com/MoDuTa/backend/issues/499)의 [12월 30일 합의](https://github.com/MoDuTa/backend/issues/499#issuecomment-8203682569)를 따른다. 인프라팀은 수집·조회·격리와 증빙을 맡고 백엔드팀은 계측과 헤더 전파를 맡는다. Zipkin으로 한 요청 안에서 서비스별 지연과 오류 구간을 확인한다. 장기 지표 수집(Prometheus), 대시보드(Grafana), 알림은 후속 작업이다.

## 배포 전제

[실행 리소스](../kubernetes/monitoring/zipkin/runtime/)는 monitoring에 zipkin 1개를 배치한다. 플랫폼 워커(`moduta.io/role=platform`)와 ClusterIP TCP 9411만 사용한다. 수집 주소는 `http://zipkin.monitoring.svc.cluster.local:9411/api/v2/spans`다. 외부 공개, PVC, IAM, Pod Identity, 별도 DB가 없다. 전용 SA와 Pod의 토큰 자동 마운트를 끄고 UID/GID 1000, RuntimeDefault, capability 전부 제거, 권한 상승 금지, 읽기 전용 루트와 메모리 /tmp 32Mi를 쓴다.

- [공식 3.6.1 릴리스](https://github.com/openzipkin/zipkin/releases/tag/3.6.1)와 [배포 이미지](https://hub.docker.com/r/openzipkin/zipkin)를 대조했다. `openzipkin/zipkin:3.6.1@sha256:d17e856dcbba7ffeefbbfc252f89ab78a4ab6faed47e646d46daad78f91b5ee2`는 Linux amd64·arm64 공통 인덱스다. 갱신 시 공식 안정판과 두 아키텍처 자식 digest, 사용자·시작 스크립트·저장 옵션을 대조한다. Deployment와 [시험 설정](../scripts/monitoring/settings.py)을 함께 갱신하고 아래 검사를 양쪽에서 반복한다.
- mem 기본 힙 160m 대신 JAVA_OPTS로 초기 128Mi·최대 512Mi를 지정한다. 로컬 PrintFlagsFinal에서 134217728·536870912바이트를 확인했다. MEM_MAX_SPANS 10000은 보존 시간이나 최대 RSS 보장이 없다. 스레드·메타스페이스·직접 메모리·임시 파일까지 1Gi에 포함한다. OOM이면 JVM을 종료한다.
- /health로 시작(5초 × 36), 준비(5초 × 3), 생존(15초 × 4)을 본다. 로컬 SIGTERM 종료는 약 2.5초(143)였다. 실제 30초 유예 내 종료와 노드 프로브 경로는 별도 확인한다. Ready만으로 수집 성공을 판정하지 않는다.
- [플랫폼 예산](pod-capacity.md)은 기존 t3.large 1대에 CPU 1,600m, 메모리 6,656Mi, 29슬롯이다. Zipkin 요청 100m·512Mi, 한도 500m·1Gi를 추가한다. Controller·Vault·VSO 자원값은 기존 선언과 일치한다. Argo CD 3.6.7 namespace-install의 7개 주 컨테이너에는 자원값이 없고 Prometheus·Grafana·Autoscaler도 산정 가정이다. 실제 requests와 DaemonSet·CNI·allocatable을 재확인한다.

| 플랫폼 상태 | Pod | 요청 m / Mi | 남는 m / Mi / 슬롯 |
| --- | ---: | ---: | ---: |
| 도입 전 또는 제거 | 14 | 1350 / 3600 | 250 / 3056 / 15 |
| 정상 | 15 | 1450 / 4112 | 150 / 2544 / 14 |
| Controller 추가 | 16 | 1550 / 4312 | 50 / 2344 / 13 |
| Zipkin 중첩 가정 | 16 | 1550 / 4624 | 50 / 2032 / 13 |
| 동시 중첩 | 17 | 1650 / 4824 | −50 / 1832 / 12 |

교체 작업을 분리하고 Recreate로 겹침을 줄인다. 단일 Pod가 내려가면 수집과 조회가 중단되며 메모리 기록이 사라진다. 수동 Pod 삭제·종료 지연 시에도 중첩을 감시한다. 중앙 단일 워커의 기존 CPU·메모리 부족은 별도로 해결해야 한다.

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
3. 승인 후에만 수동 등록하고 정책 집행을 먼저 확인한 뒤 수동 Sync한다. 자동 동기화·prune·self-heal·강제 교체·삭제를 사용하지 않는다. 렌더링 차이, 실제 imageID, Ready 1개, EndpointSlice, health, 합성 왕복을 확인한다.
4. 변경 전 증빙을 저장하고 송신을 끈다. 설정 불일치면 Sync를 보류한다. Pending, 이미지 오류, OOM, 300초 진행 기한 초과나 수집 실패 시 추가 교체를 멈추고 이벤트·배치 여유·옵션·정책을 확인한다. 이전 승인 SHA의 검토 사본에서 같은 검사를 다시 수행하고 승인 후 Application을 해당 SHA로 돌려 수동 Sync한다. 신규 설치에 복구점이 없으면 비활성 상태에서 수정·재승인을 받는다. 복구 후 합성 왕복과 증빙 재검증을 거쳐 송신 재개를 결정한다. 이전 추적은 내보낸 파일에서만 확인한다.

## 네트워크와 2027년 1월 6일 시험

[수신 정책](../kubernetes/monitoring/zipkin/runtime/networkpolicy.yaml)은 각 peer 안에서 Namespace 이름과 업무 Pod 이름 라벨을 동시에 요구한다. central(백엔드 Simulator 포함), region-001, region-002의 백엔드만 허용한다. 관리자 웹, AI 추론 서버, 외부 단말, 일반 시험 Pod는 제외한다. Zipkin 자체의 송신만 차단한다. 기존 업무 송신 격리가 없어 발신 측 정책을 추가하지 않는다. 향후 백엔드 설계 §7.7에 9411을 추가할 때 DNS·내부 API·DB·Redis·Kafka·Vault 등 기존 허용도 함께 검증한다.

- [EKS 선언](../terraform/modules/eks/addons.tf)에 enableNetworkPolicy가 명시되지 않았다. 승인 후 [VPC CNI 요구사항](https://docs.aws.amazon.com/eks/latest/userguide/cni-network-policy-configure.html)에 맞춰 애드온 버전, Linux EC2 커널·기본 인터페이스, 에이전트·정책 엔드포인트와 로그를 확인한다. 미집행이면 개방을 중단하고 클러스터 전역 변경을 별도로 심사한다. 표준 모드는 초기 허용 구간이 있고 strict는 CoreDNS 등 기존 통신을 막을 수 있다.
- [정책은 합산](https://kubernetes.io/docs/concepts/services-networking/network-policies/)된다. 다른 허용 규칙, 노드·hostNetwork 경로, 라벨 위조를 확인하고 Namespace·워크로드 생성과 라벨 변경을 RBAC·입장 정책으로 제한한다. 동일 포트에서 수집 POST와 조회 API·UI를 분리할 수 없다. 허용된 발신자도 조회할 수 있어 추가 분리가 필요하면 인증 프록시 등 별도 통제 전까지 보류한다.
- AWS 승인 전에는 아래 렌더링과 모의 검사만 한다. 각 Namespace마다 고유한 12자리 소문자 16진 run을 사용한다.

```bash
ns=central
run=$(python3 -c 'import secrets; print(secrets.token_hex(6))')
python3 scripts/monitoring/network_check.py "$ns" "$run"
python3 scripts/monitoring/network_check.py "$ns" "$run" --program
```

승인 후 한 지역씩 진행한다. 업무 라벨을 복제하지 않는다. 출력 List의 임시 Deployment 두 개와 전용 추가 정책 한 개를 검토하고 동일 이름 부재를 확인한다. 검토한 파일로 임시 생성 후 각 Deployment의 Ready Pod에 두 번째 출력을 표준 입력으로 전달한다(`kubectl -n "$ns" exec -i "$pod" -c check -- python -`). DNS와 9412 접근 실패, denied의 9411 접근 실패, allowed의 9411 health·합성 POST 202·동일 Trace 조회를 기록한다. synthetic-central, synthetic-region-001, synthetic-region-002를 구별한다. 연결 거부·시간 초과만으로 정책을 증명할 수 없다. 양성 대조, 정책 로그, Service 포트와 외부 공개 리소스 부재를 함께 확인한다. 실패·중단 시에도 해당 run의 추가 정책부터 회수하고 두 Deployment와 하위 리소스 소멸 및 기존 정책 복귀를 확인한다. 900초 sleep 종료 시 컨테이너가 다시 시작하므로 자동 정리에 의존하지 않는다.

## 백엔드 확인과 1월 13일 이후 시험

1월 6일은 네트워크만 확인한다. 최규성님과 1월 6일 전 공통 문서, 1월 4일 main 반영 후 7일까지 공통 설정, 문한일님과 12일 코드 동결 전 Gateway 반영을 확인한다. Spring Boot 4.2.1과 Micrometer Tracing·Brave 기준으로 활성화·주소·비율 환경변수 이름과 서비스명·지역 태그는 공통 PR에서 확정한다. 현재 업무 Deployment에는 주입하지 않는다.

**일반 배포는 비활성이다.** 공통 모듈에서 쿼리·개인정보·예외 메시지(중복 DB 오류의 error 태그 포함)를 제거하고 Gateway가 외부 traceparent, tracestate, b3, x-b3-*, baggage를 계측 전에 차단하는 두 변경 모두 병합·검증해야 한다. 이후 실제 배포 이미지의 반영을 확인한다.

- 기능 100%, 통합 10%, 부하 1~5%로 시작한다. 비활성 기준과 비교해 처리량, p95·p99, 오류율, CPU 크레딧·제한, GC·RSS, 전송 큐·누락을 측정한다. 증가 시 증빙을 먼저 저장하고 비율·시험 부하를 낮추거나 송신을 끈다. Zipkin 중단·지연 중에도 타임아웃과 제한된 큐로 업무가 지속되는지 본다.
- Gateway → Account, Payment → Mileage 또는 Simulator(Gateway 경유), Gateway → Rental·Station에서 동일 Trace와 부모 관계를 확인한다. 직접 생성한 WebClient 등 계측 누락과 서울·대전 식별을 확인한다.
- KafkaTemplate과 리스너(Station 사용자 설정 포함)의 observation과 헤더로 Producer → Kafka → Consumer, 재시도 토픽·실패·재처리, 반납 후 마일리지 1회 처리를 확인한다. 이벤트 본문·봉투와 Outbox 테이블을 유지한다. 비동기 발행 경계는 requestId·eventId·outboxEventId·businessId 및 시각으로 기존 로그와 대조한다. 끊어진 Trace를 합치지 않는다.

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
- 종료 0은 조회분 저장, 3은 상한 도달 또는 표본 추출로 일부만 확보, 2는 실패다. 0도 전체 모집단을 보장하지 않는다. 상한 도달 시 시간을 나눠 ID를 대조한다. 빈 결과·404는 샘플링, 지연, 보존량과 발행 로그를 확인한다. 통신·JSON·필드·부모 누락·저장 오류는 원인을 분리해 재시험한다. 없는 span을 복원하지 않는다.
- 서비스·연산·태그를 허용 목록으로 제한한다. 인증 헤더, Cookie, 키·토큰, 로그인 ID, 이름·연락처, URL·쿼리, SQL·예외 원문, 자유 annotation 등 미승인 데이터는 저장·로깅하지 않는다. 정상 계측이라도 허용되지 않은 필드는 보류하고 송신 측 정제와 계약을 재검토한다. Rental은 검증한 지역 근거가 없으면 unknown이다. moduta.region은 합성 시험용 제안이다.
- 새 하위 폴더에서 traces.json, metadata.json, summary.md와 `shasum -a 256 -c SHA256SUMS`를 확인한다. KST·버전·조건·부모 관계·오류와 예상 건수를 원장과 대조한다. 병렬 span 소요시간 합과 전체 지연을 구분한다. 승인된 비식별 시험에 한해 로컬 UI에서 같은 ID를 열고 개인정보·브라우저 사용자 정보가 없을 때만 시험번호-경로-TraceID.png로 별도 저장한다. 화면도 별도 체크섬에 포함한다.
- 매 시험 직후, 재기동·교체 전, 워커 종료 전, 환경 전체 정리 전에 접근 제한된 저장소 밖으로 이관하고 복사본 해시를 재확인한다. 실패·누락을 담당자에게 즉시 보고하고 미확보 범위를 남긴다. 유료 자원을 임의 연장하지 않고 승인된 종료 시각에 정리한다.
