# 로컬 반납 이벤트와 Transactional Outbox 검증

16차 · WBS 4.3.1.3.3 · [이슈 #31](https://github.com/MoDuTa/infra/issues/31)

17차 · WBS 4.3.1.3.4·4.3.1.3.5 · [장애 복구 절차와 점검표](recovery.md) · [이슈 #35](https://github.com/MoDuTa/infra/issues/35)

서울·대전의 반납 이력부터 중앙 모의 적립까지 같은 `eventId`를 추적한다. PostgreSQL에서 실제로 트랜잭션을 커밋·롤백하고, Apache Kafka에서 받은 발행 응답(ACK), 수신 레코드와 소비 그룹의 커밋 위치를 대조한다. 16차는 개별 이벤트의 처리와 중복 방지를 확인한다. 17차는 소비자를 중단한 동안 쌓인 메시지와 브로커를 중단한 동안 DB에 남은 발행 대기를 각각 추적하고 연속 장애에서 복구한다.

## 실행

Docker Engine과 Docker Compose v2 이상, Bash, Git, Python 3.11 이상이 필요하다. 로컬 Unix 소켓을 사용하는 Docker Desktop 또는 Linux 엔진에서 실행한다. 첫 실행에는 공개 이미지와 Python 패키지를 받을 네트워크가 필요하다. 호스트 Python에는 패키지를 설치하지 않는다.

저장소 루트에서 필요한 명령 하나를 선택한다. 옵션을 생략하면 기존 16차만 실행한다.

```sh
./scripts/check-kafka-outbox.sh --unit      # Docker 없이 16·17차 단위 검사
./scripts/check-kafka-outbox.sh --legacy    # 16차 단위 검사와 통합 시험
./scripts/check-kafka-outbox.sh --consumer  # 17차 소비 지연과 적체 해소
./scripts/check-kafka-outbox.sh --broker    # 17차 브로커 중단과 재발행
./scripts/check-kafka-outbox.sh --recovery  # 17차 연속 장애를 포함한 전체 복구 시험
./scripts/check-kafka-outbox.sh --all       # CI와 같은 16·17차 전체 검사
```

[Infrastructure CI](../../.github/workflows/infra-ci.yml)의 `Kafka / Outbox Validation`은 `--all`로 두 단계를 독립된 Compose 프로젝트에서 실행한다. 실제 코드 검사 로그에서 양쪽 결과와 정리 상태를 확인한다. 제목·본문만 편집해 생략된 검사는 집계에서 제외한다. 16차의 독립성을 확인할 때는 `--legacy`를 두 번 실행해 프로젝트 이름과 결과 경로가 서로 다르고 초기 커밋이 없는지 확인한다. 반복 실행 건수는 합산하지 않는다.

- [Compose](compose.yaml)는 백엔드 [로컬 기준](https://github.com/MoDuTa/backend/blob/95d9b363132b30b1c6329e0fd5a0ac7d595951ec/local/compose.yaml)에 맞춘 PostgreSQL 16.16 Alpine과 Kafka 4.4.0 단일 KRaft 브로커를 사용한다. ZooKeeper는 사용하지 않는다.
- [검사 컨테이너](Dockerfile)는 Python 3.13에서 실행한다. Linux arm64·amd64 이미지의 다중 플랫폼 digest와 [패키지별 wheel 해시](requirements.lock)를 고정했다. 갱신 시 두 아키텍처의 배포물과 백엔드 호환성을 다시 확인한다.
- 실행마다 새 Compose 프로젝트와 내부 전용 네트워크를 만든다. 호스트 포트와 기존 볼륨을 공유하지 않는다. DB는 임시 메모리 저장소와 로컬 신뢰 인증을, Kafka는 내부 PLAINTEXT를 사용한다. 이 설정을 공용 네트워크나 운영 환경에 사용하지 않는다.
- PostgreSQL 연결과 버전, Kafka 메타데이터와 리더·동기 복제본을 제한 시간 안에 재조회한다. 토픽 자동 생성은 끄고 시험 발행자가 두 토픽을 직접 생성한다. 원본과 `원본.mileage-central.dlt`를 각각 명시적으로 만들며 토픽별 파티션 3개, 복제 계수 1, 최소 동기 복제본 1개, 보관 10일이다.
- `EXIT`, `INT`, `TERM` 처리 시 이 프로젝트의 컨테이너·네트워크·볼륨과 전용 검사 이미지 태그만 정리한다. 공용 기본 이미지와 빌드 캐시는 삭제하지 않는다.

## 이벤트와 처리 순서

[Rental API 4.3](https://github.com/MoDuTa/backend/blob/95d9b363132b30b1c6329e0fd5a0ac7d595951ec/docs/rental/Rent_API명세서.md#ev-rnt-03)의 EV-RNT-03을 사용한다. 서울은 `001.rental.ride-ended`, 대전은 `002.rental.ride-ended`다. 메시지 키는 `payload.rentalId`다. 아래는 반납 예정 시각 전 정상 반납한 합성 예시다. 실제 실행에서는 매번 새 식별자를 발급한다.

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

1. [지역 스키마](sql/regional.sql) `seoul` 또는 `daejeon`에서 대여를 종료하고 이력과 Outbox를 한 트랜잭션에 넣는다. 같은 행이 쓰기 세션에서 보이고 커밋 전 별도 세션에서는 보이지 않아야 한다. Outbox의 JSONB에는 업무 payload만 저장한다. 최초 이력의 대여 번호·이벤트 ID로 최초 Outbox를 연결하고 대여 상태의 종료 시각, 이력의 시각, 최초 payload의 `endedAt`을 대조한다. 후속 이벤트는 최초 이력을 유지하고, 자신이 가리키는 Outbox의 ID·지역·키·payload를 별도로 대조한다.
2. [발행 처리](store.py)는 발행 시각이 된 PENDING 중 같은 토픽·키의 더 앞선 PENDING이 없는 행을 `FOR UPDATE SKIP LOCKED`로 잠근다. 별도 발행 처리기가 같은 행을 집거나 후행 이벤트를 앞질러서는 안 된다.
3. [브로커 연결](broker.py)은 저장한 필드로 봉투를 복원해 `acks=all`과 생산자 멱등성을 사용한다. 실제 ACK를 받은 후에만 SENT와 `sent_at`을 기록한다. 실패 시 같은 ID로 1초·5초·30초 뒤, 이후 5분 간격으로 시도한다. 최초 시도와 재시도 10회를 소진하면 일시적 실패는 계속 대기하고 영구 실패는 FAILED로 분류한다.
4. 중앙 그룹 `mileage-central` 하나가 두 지역을 함께 구독한다. 유효한 커밋이 없는 새 그룹은 `earliest`로 시작한다. 자동 오프셋 저장·커밋을 끄고 기존 커밋을 강제로 초기화하지 않는다.
5. [계약 검사](contract.py) 후 [중앙 스키마](sql/central.sql)에 대여별 최초 종료·정정 기록, 모의 적립 원장과 잔액 증가 횟수를 함께 기록한다. 별도 세션에서 DB 커밋을 확인한 뒤 해당 메시지의 다음 오프셋만 동기 커밋한다.

### Mileage의 대여별 판정

[API 5장](https://github.com/MoDuTa/backend/blob/95d9b363132b30b1c6329e0fd5a0ac7d595951ec/docs/mileage/Mileage_API명세서.md#L1292-L1298)과 [ERD의 잠금 규칙](https://github.com/MoDuTa/backend/blob/95d9b363132b30b1c6329e0fd5a0ac7d595951ec/docs/mileage/Mileage_ERD.md#L605)에 맞춰 `eventId`는 추적에 쓴다. Mileage는 공통 `processed_event`를 쓰지 않는다. 동일 ID 재수신도 `rental_earn`에 대여 번호로 삽입을 시도하고 충돌 시 기존 행을 사용한다. `SELECT … FOR UPDATE`로 행을 잠근 채 최초 수신·사유, 정정 수신·판정 여부와 적립 여부를 확인한다. EV-RNT-02의 `feeRevision`은 EV-RNT-03의 중복 판정에 영향을 주지 않는다.

- [F-MIL-06](https://github.com/MoDuTa/backend/blob/95d9b363132b30b1c6329e0fd5a0ac7d595951ec/docs/mileage/Mileage_기능명세서.md#L635-L640)에 따라 최초 종료가 도난 전환이고 미적립일 때만 단말 반납 증빙에 따른 정정으로 한 번 다시 판정한다. 이미 적립했거나 관리자 처리·도난 신고였다면 정정 수신만 남긴다. 관리자 처리와 도난 신고 후의 정정은 잘못된 상류 입력을 재현한 사례다. [현재 Java 판정](https://github.com/MoDuTa/backend/blob/95d9b363132b30b1c6329e0fd5a0ac7d595951ec/services/mileage/src/main/java/com/moduta/mileage/application/earn/ProcessRideEndedEarn.java#L143-L174)은 처리 완료·지급 0·정상 반납 외 종료를 검사하지만 최초 사유를 도난 전환으로 직접 한정하지 않는다. 로컬 시험은 발행 계약을 적용하고 실제 연동에서 이 차이를 다시 확인한다.
- [D-RNT-102·133](https://github.com/MoDuTa/backend/blob/95d9b363132b30b1c6329e0fd5a0ac7d595951ec/docs/rental/Rent_기능명세서.md)에 따라 도난 전환은 기한 경과 후로 둔다. 정정은 실제 잠금 시각과 Rental이 유예시간을 반영해 다시 계산한 `isLateReturn`을 사용한다. 시험용 잠금 시각은 대여 20분 후와 75분 후로 나누고, 예정 시각은 대여 60분 후로 둔다. 연체 사례는 유예시간도 지났다고 가정한다.
- 정정 선착 시 그 값으로 한 번 판정하고 늦은 최초 종료는 이력만 채운다. 미적립으로 끝난 판정도 저장한다. 같은 ID나 새 ID로 다시 온 정정으로 추가 적립하지 않는다.

### 지역 불일치의 처리 기준

중앙 구독에서 토픽과 봉투의 지역 불일치는 재시도로 복구할 수 없는 계약 오류로 분류한다. [백엔드 공통 규격](https://github.com/MoDuTa/backend/blob/95d9b363132b30b1c6329e0fd5a0ac7d595951ec/docs/백엔드_디렉터리_설계.md#L596-L602)과 실패 토픽 접미사를 적용한 **로컬 검증 가정**이다. 지역 서비스가 자기 지역 이외의 중앙 이벤트를 걸러내는 규칙과 구분한다. 현재 Mileage 처리기는 봉투의 지자체를 확인하지만 토픽과 키를 직접 대조하지 않는다. 실제 서비스 연동 시 불일치 분류와 처리 주체를 재확인한다.

원본과 같은 파티션 번호로 실패 토픽(DLT)에 키와 봉투를 전달한다. 별도 시험 관측자가 해당 ACK 위치에서 원문을 읽어 대조한다. 원본 그룹의 위치를 건너뛰지 않는다. 전송 실패 시 원본 위치를 유지한다. 전송 ACK 후 원본 커밋 전 중단 시 같은 그룹으로 재수신하므로 DLT에 중복될 수 있다. 처리 완료 후에만 원본의 다음 위치를 커밋한다. 관측자는 시험 전용이며 운영 앱에 DLT 읽기 권한을 부여하지 않는다.

## 통합 시험과 성공 기준

16차는 계약·증빙 단위 시험 26건과 [통합 시나리오 22건](integration.py)을 실행한다. 기존 단위 19건과 통합 15건을 유지하고 각각 7건을 추가했다. [동시 처리 검사](races.py)는 통합 실행의 필수 조건이다. 별도 연결 세 개로 같은 이벤트의 중복과 최초·정정 경합에서 PostgreSQL의 `pg_blocking_pids`를 대조한다. 다른 대여는 앞선 커밋을 기다리지 않고 처리돼야 한다. 이 세 검사는 통합 건수에 다시 더하지 않는다.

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
| wrong-region | 대전 이벤트를 서울 토픽에 직접 넣고 DLT 전송 실패·ACK 후 중단·재기동을 거쳐 같은 파티션의 후속 정상 건만 적립 |
| history-linkage | 최초·후속 모두 이력 ID, Outbox ID, 키·지역·시각 등 8가지 변조를 차단하고 정상 원본 재검사 |
| same-user-rentals | 같은 이용자의 두 대여를 각각 한 번 처리해 잔액 증가 2회 |
| late-theft-correction, repeated-correction | 연체 정정은 0회, 정상 정정은 1회. 같은 ID와 새 ID 재전달 후에도 최초 판정 유지 |
| admin-return-correction, admin-closed-correction, reported-correction | 관리자 반납·관리자 종료·도난 신고 뒤 적립 0회 |

## 결과 조회와 실패 대응

16차 스크립트가 출력하는 `Evidence directory`에 `report.json`, Kafka 버전과 검사 컨테이너 종료 코드를 남긴다. 터미널 요약의 위치는 순서대로 파티션, 수신 오프셋, 커밋 후 위치다. 위치 `-1001`은 이 클라이언트에서 유효한 커밋이 없다는 뜻이다.

```sh
# REPORT에 실행 결과 파일의 절대 경로를 지정한다.
python3 scripts/kafka-outbox/summary.py "$REPORT"
# jq를 사용할 경우 한 사건의 모든 단계만 추려 본다.
jq --arg id "$EVENT_ID" '.cases[] | select(.events[$id]) | {scenario, success, event: .events[$id]}' "$REPORT"
```

[저장본 검사](summary.py)는 시나리오 이름·순서와 이벤트 목록, [증빙 검사](evidence.py)는 SQL 상태와 실제 전달 위치를 대조한다. `success=true`만으로 통과하지 않는다.

- 일반 발행은 최초 이력과 현재 이벤트의 `link`, PENDING, 실제 ACK와 SENT, 수신 및 업무 결과가 필요하다. `link`의 `firstEventId`·`firstEndedAt`은 최초 이력, `eventId`·`endedAt`은 현재 발행이다. `role`은 initial 또는 following이다.
- 저장 롤백은 이력·Outbox가 모두 0이며 전송·수신이 없어야 한다. 발행 실패는 실제 오류와 시도 횟수, 다음 재시도 또는 FAILED를 확인한다. 직접 주입은 발행 출처와 ACK·수신 기록이 필요하다.
- 처리 완료 오프셋은 해당 파티션의 `offset + 1`과 정확히 같아야 한다. commit-gap은 먼저 위치 유지, 같은 위치 재수신, 추가 적립 없이 최종 커밋을 대조한다. wrong-region은 전송 실패·DLT 중복 ACK와 읽기 결과, 같은 파티션 후속 정상 처리 및 로그 끝 도달까지 검사한다.
- `startup`의 low·high·committed·observed, 재시작 시 `resumed`를 확인한다. 빈 파티션은 최초 EOF 위치로 대조한다.
- `events[eventId]`에서 `outbox`의 상태·횟수와 `publish`의 ACK·실패 기록을 구분한다. ACK 후 롤백된 시도는 DB 횟수에 남지 않는다. 소비자에 직접 주입한 시험 메시지에는 Outbox 기록이 없다.
- 실패한 회차는 별도 세션에서 커밋을 확인한 뒤 `failure.failed_at`에 PostgreSQL의 실패 처리 시각을 남긴다. [예약 간격 검증](recovery.md#발행-재시도-대조표)은 같은 회차의 `next_attempt_at`과 비교한다. 재시도 한도에 도달한 일시적 오류는 300초 뒤로 예약하고, 영구 실패(`FAILED`)와 성공(`SENT`)은 다음 예약이 없다.
- `receipts`의 위치·이벤트 ID·키, `committedBefore`·`afterDbOffset`·`committedAfter`, DB 전후 원장과 잔액, `decision`을 대조한다. `consumed`는 재수신을 포함하며 `applied`는 해당 이벤트로 증가한 원장 건수다.
- 이미지·패키지 실패 시 Docker 연결과 버전, 여유 공간, 레지스트리 연결 및 고정 해시를 확인한다. 인증이나 해시 검사를 끄지 않는다.
- 연결 시간 초과 시 로컬 엔진 메모리와 브로커 기동을 확인한다. 실행 중 다른 터미널에서 출력된 프로젝트 이름으로 `docker compose -p "$PROJECT" -f scripts/kafka-outbox/compose.yaml logs db kafka`를 조회할 수 있다. 실패한 시나리오는 표준 오류와 부분 JSON에서 확인한다. 기동 실패로 JSON이 없을 때도 검사 실패다.
- 강제 종료 또는 엔진 장애로 자원이 남으면 해당 실행의 프로젝트 이름과 레이블을 확인한 후 그 프로젝트만 정리한다. 기존 `moduta-local`과 다른 프로젝트에 대한 정리 명령이나 전체 prune은 사용하지 않는다.

## 검증 범위와 교체 절차

[백엔드 기준 커밋](https://github.com/MoDuTa/backend/tree/95d9b363132b30b1c6329e0fd5a0ac7d595951ec)의 [공통 모듈](https://github.com/MoDuTa/backend/tree/95d9b363132b30b1c6329e0fd5a0ac7d595951ec/common/event)과 테이블, 잠금·재시도·봉투 규칙을 대조했다. 지역 Rental의 [발행 목록](https://github.com/MoDuTa/backend/blob/95d9b363132b30b1c6329e0fd5a0ac7d595951ec/services/rental-regional/src/main/resources/application.yaml#L9-L19)에는 아직 `ride-ended`가 없다. 중앙 Mileage에는 [수신 처리기](https://github.com/MoDuTa/backend/blob/95d9b363132b30b1c6329e0fd5a0ac7d595951ec/services/mileage/src/main/java/com/moduta/mileage/infra/event/consume/RideEndedHandler.java#L19-L57)가 추가됐다. 이 시험은 Python으로 반납·발행 처리·소비를 재현한다. 백엔드 저장소 인증이나 서비스 기동이 필요하지 않다.

모의 적립은 정상 반납, 연체 여부와 최소 이용 시간 5분을 확인하고 증가 횟수만 센다. 시험에서는 반납분만 지급한다고 가정해 한 대여당 모의 원장 1건과 잔액 증가 1회를 확인한다. [실제 Mileage](https://github.com/MoDuTa/backend/blob/95d9b363132b30b1c6329e0fd5a0ac7d595951ec/services/mileage/src/main/java/com/moduta/mileage/application/earn/ProcessRideEndedEarn.java#L318-L344)는 대여·반납별로 원장을 따로 기록하고 합산 잔액을 한 번 늘린다. 탈퇴하지 않은 회원, 운영 중인 지역, 지급 가능 예산과 한도를 가정한다. 실제 대여·반납별 지급액, 운영 이력, 예산, AI 산정, 회원 상태는 검증하지 않는다. 실제 서비스가 완성되면 발행 목록과 소비자 등록을 확인하고 모의 입력·소비를 실제 Rental 및 Mileage로 교체한다. 같은 ID와 업무 키로 Outbox, 브로커, 처리 기록과 실제 원장·잔액을 다시 대조한다.

[운영 시험 후보](../../terraform/modules/kafka/README.md)는 기존 4.3.2를 유지한다. 승인 후 버전 호환성, TLS와 SASL_SSL·SCRAM, 인증서, 토픽·그룹 ACL, 접근 경계와 내구성을 실환경에서 확인한다. 장시간 중단 및 보존 기간을 넘긴 뒤의 원본 대조와 복원은 [로컬 장애 복구 시험](recovery.md)의 범위 밖이다.
