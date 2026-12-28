# 로컬 반납 이벤트와 Transactional Outbox 검증

WBS 4.3.1.3.3 · [이슈 #31](https://github.com/MoDuTa/infra/issues/31)

서울·대전의 반납 이력부터 중앙 모의 적립까지 같은 `eventId`를 추적한다. PostgreSQL에서 실제로 트랜잭션을 커밋·롤백하고, Apache Kafka에서 받은 발행 응답(ACK), 수신 레코드와 소비 그룹의 커밋 위치를 대조한다.

## 실행

Docker Engine과 Docker Compose v2 이상, Bash, Python 3.11 이상이 필요하다. 로컬 Unix 소켓을 사용하는 Docker Desktop 또는 Linux 엔진에서 실행한다. 첫 실행에는 공개 이미지와 Python 패키지를 받을 네트워크가 필요하다. 호스트 Python에는 패키지를 설치하지 않는다.

저장소 루트에서 다음 명령을 실행한다.

```sh
./scripts/check-kafka-outbox.sh --unit  # Docker 없이 계약 및 증빙 검증
./scripts/check-kafka-outbox.sh         # 단위 검사 후 실제 통합 시험
```

[Infrastructure CI](../../.github/workflows/infra-ci.yml)의 `Kafka / Outbox Validation`도 두 번째 명령을 실행한다. 통합 시험이 중단되면 전체 실행은 실패한다. 독립성 확인 시 전체 명령을 두 번 실행하고 두 출력의 프로젝트 이름·결과 경로가 다르며 각 실행의 초기 오프셋에 커밋이 없는지 확인한다. 두 실행의 시험 수를 더하지 않는다.

- [Compose](compose.yaml)는 백엔드 [로컬 기준](https://github.com/MoDuTa/backend/blob/91f52d4afc81a3b493afb80d2f31aacb610817dc/local/compose.yaml)에 맞춘 PostgreSQL 16.16 Alpine과 Kafka 4.4.0 단일 KRaft 브로커를 사용한다. ZooKeeper는 사용하지 않는다.
- [검사 컨테이너](Dockerfile)는 Python 3.13에서 실행한다. Linux arm64·amd64 이미지의 다중 플랫폼 digest와 [패키지별 wheel 해시](requirements.lock)를 고정했다. 갱신 시 두 아키텍처의 배포물과 백엔드 호환성을 다시 확인한다.
- 실행마다 새 Compose 프로젝트와 내부 전용 네트워크를 만든다. 호스트 포트와 기존 볼륨을 공유하지 않는다. DB는 임시 메모리 저장소와 로컬 신뢰 인증을, Kafka는 내부 PLAINTEXT를 사용한다. 이 설정을 공용 네트워크나 운영 환경에 사용하지 않는다.
- PostgreSQL 연결과 버전, Kafka 메타데이터와 리더·동기 복제본을 제한 시간 안에 재조회한다. 토픽 자동 생성은 끄고 시험 발행자가 두 토픽을 직접 생성한다. 토픽별 파티션 3개, 복제 계수 1, 최소 동기 복제본 1개, 보관 10일이다.
- `EXIT`, `INT`, `TERM` 처리 시 이 프로젝트의 컨테이너·네트워크·볼륨과 전용 검사 이미지 태그만 정리한다. 공용 기본 이미지와 빌드 캐시는 삭제하지 않는다.

## 이벤트와 처리 순서

[Rental API 4.3](https://github.com/MoDuTa/backend/blob/91f52d4afc81a3b493afb80d2f31aacb610817dc/docs/rental/Rent_API명세서.md#ev-rnt-03)의 EV-RNT-03을 사용한다. 서울은 `001.rental.ride-ended`, 대전은 `002.rental.ride-ended`다. 메시지 키는 `payload.rentalId`다. 아래는 반납 예정 시각 전 정상 반납한 합성 예시다. 실제 실행에서는 매번 새 식별자를 발급한다.

```json
{
  "eventId": "0193d4e7-1da0-7fa4-a501-f4c7b1633003",
  "eventType": "EV-RNT-03",
  "schemaVersion": 1,
  "occurredAt": "2026-12-19T14:20:45+09:00",
  "tenantId": "001",
  "payload": {
    "rentalId": "001-0193d4e7-1da0-7fa4-a501-f4c7b1632001",
    "userId": "0193d4e7-1da0-7fa4-a501-f4c7b1632040",
    "bikeNo": "001-000123",
    "startedAt": "2026-12-19T14:00:12+09:00",
    "rentStationId": "001-0193d4e7-1da0-7fa4-a501-f4c7b1632101",
    "dueAt": "2026-12-19T15:00:12+09:00",
    "endedAt": "2026-12-19T14:20:40+09:00",
    "returnStationId": "001-0193d4e7-1da0-7fa4-a501-f4c7b1632102",
    "endReason": "RETURNED",
    "isLateReturn": false,
    "isNoCharge": false,
    "isCorrection": false
  }
}
```

1. [지역 스키마](sql/regional.sql) `seoul` 또는 `daejeon`에서 대여를 종료하고 이력과 Outbox를 한 트랜잭션에 넣는다. 같은 행이 쓰기 세션에서 보이고 커밋 전 별도 세션에서는 보이지 않아야 한다. Outbox의 JSONB에는 업무 payload만 저장한다.
2. [발행 처리](store.py)는 발행 시각이 된 PENDING 중 같은 토픽·키의 더 앞선 PENDING이 없는 행을 `FOR UPDATE SKIP LOCKED`로 잠근다. 별도 발행 처리기가 같은 행을 집거나 후행 이벤트를 앞질러서는 안 된다.
3. [브로커 연결](broker.py)은 저장한 필드로 봉투를 복원해 `acks=all`과 생산자 멱등성을 사용한다. 실제 ACK를 받은 후에만 SENT와 `sent_at`을 기록한다. 실패 시 같은 ID로 1초·5초·30초 뒤, 이후 5분 간격으로 시도한다. 최초 시도와 재시도 10회를 소진하면 일시적 실패는 계속 대기하고 영구 실패는 FAILED로 분류한다.
4. 중앙 그룹 `mileage-central` 하나가 두 지역을 함께 구독한다. 유효한 커밋이 없는 새 그룹은 `earliest`로 시작한다. 자동 오프셋 저장·커밋을 끄고 기존 커밋을 강제로 초기화하지 않는다.
5. [계약 검사](contract.py) 후 [중앙 스키마](sql/central.sql)에 처리 번호, 업무 판정, 적립 원장과 잔액 증가 횟수를 함께 기록한다. 별도 세션에서 DB 커밋을 확인한 뒤 해당 메시지의 다음 오프셋만 동기 커밋한다.

`eventId`는 같은 전달의 반복을 가린다. 새 번호로 같은 종료가 와도 EV-RNT-03은 대여 번호와 정정 여부로 중복을 판정한다. 요금 확정·정정 EV-RNT-02는 대여 번호와 `feeRevision`을 사용한다. 차수 변경은 새 적립 사유가 아니다. 정정은 최초 종료와 구분해 기록하되 원장의 대여 번호는 한 번만 허용한다. ACK 이후 프로세스가 중단되면 다시 발행될 수 있으므로 브로커의 단 한 번 전달을 전제하지 않는다.

## 통합 시험과 성공 기준

[15개 시나리오](integration.py)는 하나의 새 환경에서 순서대로 실행한다. 커밋하지 않은 잘못된 지역 메시지는 마지막에 넣는다.

| 시나리오 | 확인할 결과 |
| --- | --- |
| normal-prepublished | 서울 1건 선발행 후 여섯 파티션의 시작점 대조, 이력·Outbox·원장·잔액 증가 각 1건 |
| history-rollback, outbox-rollback | 각 테이블에 별도로 INSERT 실패를 일으켜 대여 미종료, 이력·Outbox 0건 확인 |
| duplicate-event | 같은 ID가 서로 다른 두 오프셋에 도착해도 적립 1회 |
| business-key-order-and-lock | 두 연결로 선점·순서 확인, 다른 ID와 추가 feeRevision에도 같은 종료 적립 1회 |
| consumer-rollback | 쓰기 세션에서 처리·적립을 확인한 후 커밋 전 실패, 전체 롤백과 같은 위치 재수신 |
| commit-gap | DB 커밋 후 오프셋 저장 전 소비 중단, 같은 그룹 재기동 후 추가 적립 0건 |
| seoul-and-daejeon | 중앙 그룹이 두 지역을 수신하고 각각 올바른 지역에 기록 |
| already-credited-correction | 이미 적립된 대여의 정정은 별도 판정만 기록 |
| theft-correction | 도난 전환 미적립 후 반납 정정으로 1회 적립 |
| correction-before-original | 정정 이후 도착한 최초 종료는 대조용으로만 보존 |
| ack-before-sent-crash | ACK 후 발행 트랜잭션 롤백, 동일 Outbox 재발행과 물리 메시지 2건, 적립 1회 |
| delivery-timeout | 검사 컨테이너의 닫힌 루프백 포트로 발행해 시간 초과, 선행 건 대기 후 정상 재발행 |
| retry-limit | 이전 시도 10회를 DB에 주입하고 실제 전송 시간 초과와 생산자 크기 한도 초과를 각각 발생시켜 PENDING·FAILED 대조 |
| wrong-region | 대전 이벤트를 서울 토픽에 직접 넣어 처리·잔액 변경·오프셋 진전 차단 |

## 결과 조회와 실패 대응

스크립트가 출력하는 `Evidence directory`에 `report.json`, Kafka 버전과 검사 컨테이너 종료 코드를 남긴다. 터미널 요약의 위치는 순서대로 파티션, 수신 오프셋, 커밋 후 위치다. 위치 `-1001`은 이 클라이언트에서 유효한 커밋이 없다는 뜻이다.

```sh
# REPORT에 실행 결과 파일의 절대 경로를 지정한다.
python3 scripts/kafka-outbox/summary.py "$REPORT"
# jq를 사용할 경우 한 사건의 모든 단계만 추려 본다.
jq --arg id "$EVENT_ID" '.cases[] | select(.events[$id]) | {scenario, success, event: .events[$id]}' "$REPORT"
```

- `startup`의 low·high·committed·observed, 재시작 시 `resumed`를 확인한다. 빈 파티션은 최초 EOF 위치로 대조한다.
- `events[eventId]`에서 `outbox`의 상태·횟수와 `publish`의 ACK·실패 기록을 구분한다. ACK 후 롤백된 시도는 DB 횟수에 남지 않는다. 소비자에 직접 주입한 시험 메시지에는 Outbox 기록이 없다.
- `receipts`의 위치·이벤트 ID·키, `committedBefore`·`afterDbOffset`·`committedAfter`, DB 전후 원장과 잔액, `decision`을 대조한다. `consumed`는 재수신을 포함하며 `applied`는 해당 이벤트로 증가한 원장 건수다.
- 이미지·패키지 실패 시 Docker 연결과 버전, 여유 공간, 레지스트리 연결 및 고정 해시를 확인한다. 인증이나 해시 검사를 끄지 않는다.
- 연결 시간 초과 시 로컬 엔진 메모리와 브로커 기동을 확인한다. 실행 중 다른 터미널에서 출력된 프로젝트 이름으로 `docker compose -p "$PROJECT" -f scripts/kafka-outbox/compose.yaml logs db kafka`를 조회할 수 있다. 실패한 시나리오는 표준 오류와 부분 JSON에서 확인한다. 기동 실패로 JSON이 없을 때도 검사 실패다.
- 강제 종료 또는 엔진 장애로 자원이 남으면 해당 실행의 프로젝트 이름과 레이블을 확인한 후 그 프로젝트만 정리한다. 기존 `moduta-local`과 다른 프로젝트에 대한 정리 명령이나 전체 prune은 사용하지 않는다.

## 검증 범위와 교체 절차

[백엔드 기준 커밋](https://github.com/MoDuTa/backend/tree/91f52d4afc81a3b493afb80d2f31aacb610817dc)의 [공통 모듈](https://github.com/MoDuTa/backend/tree/91f52d4afc81a3b493afb80d2f31aacb610817dc/common/event)과 테이블, 잠금·재시도·봉투 규칙을 대조했다. 지역 Rental의 발행 목록에는 아직 `ride-ended`가 없고 중앙 Mileage의 반납 소비도 미구현이다. 이 시험은 Python으로 반납·발행 처리·소비를 재현한다. 백엔드 저장소 인증이나 서비스 기동이 필요하지 않다.

모의 적립은 정상 반납, 연체 여부와 최소 이용 시간 5분을 확인하고 증가 횟수만 센다. 운영 금액, 예산, AI 산정, 실제 회원 상태는 검증하지 않는다. 실제 서비스가 완성되면 발행 목록과 소비자 등록을 확인하고 모의 입력·소비를 실제 Rental 및 Mileage로 교체한다. 같은 ID와 업무 키로 Outbox, 브로커, 처리 기록과 실제 원장·잔액을 다시 대조한다.

[운영 시험 후보](../../terraform/modules/kafka/README.md)는 기존 4.3.2를 유지한다. 승인 후 버전 호환성, TLS와 SASL_SSL·SCRAM, 인증서, 토픽·그룹 ACL, 접근 경계와 내구성을 실환경에서 확인한다. 장시간 소비 중단·적체 해소와 브로커 재기동은 후속 WBS에서 검증한다.
