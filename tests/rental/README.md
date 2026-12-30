# #33 3차 · 재고 이벤트 수신과 지자체 격리

## 실제 실행과 시험 입력

백엔드 `4c748ca0e4369158c46dc1a59739fd2be0be652c` 기준으로 Rental 발행부만 시험용 EV-RNT-05로 대체한다. #39의 격리된 실험 환경, #34의 Station 두 인스턴스와 SQL·조회 검사, #28의 응답 검사를 재사용한다. 외부 포트를 열지 않고 매 실행마다 빈 DB와 Kafka, Redis를 준비한다.

| 단계 | 서울 재고 / 차수 | 대전 재고 / 차수 | 서울 안내 | 대전 안내 |
|---|---|---|---|---|
| 초기 | 5 / 1 | 5 / 1 | 정상 | 정상 |
| 감소 이벤트 | 4 / 2 | 5 / 1 | 정상 | 정상 |
| 복원 이벤트 | 5 / 3 | 5 / 1 | 정상 | 정상 |
| 서울 상태 PAUSED | 5 / 3 | 5 / 1 | 반납만 가능 | 정상 |
| 서울 상태 ACTIVE | 5 / 3 | 5 / 1 | 정상 | 정상 |

초기 데이터 생성 후 재고 테이블을 직접 변경하지 않는다. Kafka 토픽 `001.rental.station-stock-changed`에 서울 대여소 ID를 키로 발행한다. 합성 이벤트의 occurredAt과 changedAt은 동일한 한국 시각(+09:00)이다. 감소·복원 단계에서만 직전 차수와 수량을 허용하고 60초 안에 목표값을 확인해야 한다. 중지·재개 때는 차수 3과 재고 5를 즉시 확인한다. 모든 단계의 지도·검색·상세 응답에서 hasReturnStation이 true인지 검사한다. 각 단계에서 두 스키마의 대여소 ID·행 수·재고·차수, Redis의 `tenant:status:001`과 `tenant:status:002`, 양쪽 지도·검색·상세 HTTP 응답을 대조한다. Redis는 지자체 운영 상태에 쓰이며 재고는 PostgreSQL에서 확인한다.

## 미실시 범위

- INT-008·009 실제 대여·반납과 INT-010 전국 중복 대여, INT-011 타 지역 반납 차단은 미실시다. [대여 승인 이슈](https://github.com/MoDuTa/backend/issues/543)와 [단말 판정 코드](https://github.com/MoDuTa/backend/blob/4c748ca0e4369158c46dc1a59739fd2be0be652c/services/rental-regional/src/main/java/com/moduta/rental/regional/application/device/DeviceEventRecorder.java)를 참고한다.
- INT-012는 재고 이벤트 수신 이후 Station 관점만 확인한다. 백엔드 Rental 담당자가 실제 승인·판정 및 이벤트 발행을 병합한 뒤 인프라 담당자가 동일 비교를 실제 요청으로 재검증한다. 통합 일정은 병합 시점에 따라 확정한다.
- 이 검사는 실제 대여 가능 여부, Kafka 장애 복구, AWS 배포를 판정하지 않는다.

## 실행

단위 검사는 인프라 루트에서 `python3 -B -m unittest discover -s tests/rental -v`로 실행한다. 실제 검사는 Linux, 로컬 Docker Engine과 Compose v2, Python 3, Git 및 위 커밋이 있는 백엔드 저장소가 필요하다. Docker·DB·Redis 등 외부 환경 설정이 없는 셸을 사용한다.

```bash
TENANT_DATA_ENV=local-test BACKEND_REPO=/absolute/path/to/backend python3 -B -u tests/rental/inventory.py
```

실패 시 마지막 Checking 단계와 오류를 확인한다. 이벤트 시간 초과는 토픽과 소비자, Redis 불일치는 지자체 상태 키, HTTP 오류는 Station 계약을 점검한다. 종료 시 생성한 컨테이너·네트워크·임시 이미지를 정리한다.
