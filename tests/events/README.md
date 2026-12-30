# 4차 반납 이벤트 통합 검증 (#33)

## 실행

Linux, Docker Compose v2, Git, OpenSSL, Python 3.9 이상이 필요하다. 기존 #32 검증용 DB와 Kafka 구성, 1차 Redis, 3차 백엔드 빌드 도구를 재사용한다. 매번 별도 Compose 프로젝트를 만들고 종료 시 해당 볼륨을 삭제한다.

```bash
python3 -B -m unittest discover -s tests/events -v
export BACKEND_REPO=/absolute/path/to/backend
export BACKEND_REF=a6ed5c63198befb4616612c53108f43309682f92
bash tests/events/run.sh
```

## 검증 범위

- 모의 입력 — #32의 반납 처리와 PostgreSQL Outbox를 사용한다. 지자체 상태, 예산, 대여소 지급 정책을 테스트 DB에 준비한다.
- 실제 연동 — Kafka ACK 위치에서 EV-RNT-03 원문과 키를 확인하고 Mileage, Statistics, Rental Central의 그룹별 커밋 위치를 확인한다. DB 결과는 rentalId와 userId로 대조한다.
- 서울 반납 후 같은 eventId를 다시 발행한다. 대여 200P와 반납 100P, 통계와 이력 각 1건이 유지되어야 한다.
- Mileage 중단 중 대전 반납을 발행한다. 다른 두 그룹의 처리와 Mileage 미적립을 확인한 뒤 재시작해 적립을 확인한다.
- Kafka 중단 중 서울 반납을 저장한다. 발행 실패 후 PENDING 보존을 확인하고 복구 후 테스트 코드가 재발행한다. 최종 3건의 잔액과 예산 차감 합계는 각각 900P여야 한다.
- Mileage가 만든 EV-MIL-02 요청을 사용자별 1건씩 확인하고 Outbox와 Kafka의 ID, 토픽, 키, 본문 및 지급액을 대조한다.

## 백엔드 구현 후 추가할 검증

- Rental Regional — 실제 반납 API부터 EV-RNT-03 저장과 자동 재시도까지 연결한다. 현재 모의 발행 결과만으로 운영 Relay의 복구를 보장할 수 없다.
- Notification — EV-MIL-02 소비와 최종 발송을 확인한다. 현재 확인 범위는 Kafka에 기록된 알림 요청까지다.

단일 브로커의 중단과 재시작을 다룬다. AWS 장애 조치와 다중 브로커 복제는 검증 범위에서 제외한다.

## 지역별 대조 기준

원본 EV-RNT-03의 지자체와 사용자로 원장 및 중앙 이력을 대조한다. RENT 200P와 RETURN 100P를 구분하고 최종 통계와 예산은 서울(001) 2건·600P, 대전(002) 1건·300P로 확인한다. central.mileage.alert-requested의 수신자, causeId, businessId, params.rentalId 및 params.tenantId도 원본 반납과 대조한다.
