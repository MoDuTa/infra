# 서울·대전 대여소 조회 시험

인프라 #27 · WBS 4.3.2.1.4. 서울 조회가 늘어나는 동안 대전의 같은 API가 어떻게 달라지는지 확인한다. 이번 범위는 로컬 모의 시험이다. 실환경 시험 예정일은 2027-01-19~20이며 부하 규모와 성능 합격 기준은 미정이다.

## 준비와 실행

Node.js 24 LTS와 Grafana k6 v2.4.0을 사용했다. npm 의존성은 없다. [공식 릴리스](https://github.com/grafana/k6/releases/tag/v2.4.0)에서 운영체제에 맞는 압축 파일을 받아 체크섬을 대조하고 푼다. 실행 파일을 PATH에 두거나 K6_BIN에 절대 경로를 넣는다. Windows amd64 ZIP의 SHA-256은 `aaa90b3afc336faf90172c7addf45c4f41305f6f188e3d564f79466e80ac68e3`이다. 이 폴더의 `.tools/k6-v2.4.0-windows-amd64/k6.exe`도 자동 인식한다.

저장소 루트에서 아래 명령으로 전체 검증을 시작한다. 별도로 서버를 켤 필요가 없다.

```powershell
Set-Location scripts/k6
node --version
node verify.mjs
```

verify는 매 시험마다 127.0.0.1의 임시 포트를 열고 종료 시 닫는다. 외부 대상 환경변수를 사용하지 않는다. 정상 시나리오 6개, 빈 배열·묶음·재고·오류 응답 11종과 실행 조건 오류 10종을 검사한다. 오류 주입 시험에서는 k6 종료 코드 99가 나와야 검증에 통과한다.

개별 실행은 같은 폴더에서 두 터미널을 사용한다. 첫 터미널에서 `node mock.mjs`로 모의 서버를 열고 두 번째 터미널에서 원하는 명령 하나를 실행한다. 종료는 각 터미널에서 Ctrl+C를 누른다.

```powershell
node run.mjs smoke
node run.mjs load
node run.mjs stress
node run.mjs spike
node run.mjs regional-isolation
node run.mjs recovery
```

| 실행 이름 | 구간 순서 |
|---|---|
| smoke | 지역별 1 VU가 각 API를 한 번씩 조회한다. 총 6회이며 20초 안에 끝낸다. |
| load | 두 지역 모두 기본 VU 유지 |
| stress | 기본 → 점진 증가 → 높은 수준 유지 → 점진 감소 → 기본 |
| spike | 기본 → 즉시 최고치 → 기본 |
| regional-isolation | 양쪽 기본 → 서울 증가 → 서울 급증 → 서울 기본·대전 증가 → 양쪽 기본 |
| recovery | 양쪽 기본 → 높은 수준 유지 → 기본 복귀 |

각 지역은 별도 k6 실행기로 동작한다. VU 하나가 세 API를 순환하며 요청마다 대기한다. 응답이 늦어지면 같은 VU에서 RPS도 감소할 수 있다. 점진 증가 구간의 목표 VU는 구간 끝에 도달한다. 급증·복귀는 즉시 전환한다.

## API와 합성 데이터

백엔드 develop `ffdf86a`의 Gateway RT-GWY-54 및 Station API-STN-01~03을 기준으로 한다. GET만 사용하며 `X-Tenant-ID`는 서울 `001`, 대전 `002` 문자열이다. 인증 헤더, 쿠키 파일과 실제 회원 자료는 필요 없다.

| API | Gateway 경로 | 검사 |
|---|---|---|
| map | `/api/station/maps?south=…&west=…&north=…&east=…` | POINTS 또는 CLUSTERS, 요청 경계, 묶음 수량, 지역 안내 |
| search | `/api/station/searches?q=…` | UTF-8 검색어, 목록과 페이지 정보, 빈 결과 허용 |
| detail | `/api/station/stations/{stationId}` | 요청 ID 일치, 주소, 거치대 수, 운영 정보 및 반납처 여부 |

개별 지점은 지역 번호와 대여소 ID 접두사를 함께 확인한다. 묶음에는 지역 번호가 없어 좌표 경계와 응답 구조만 검사한다. 빈 배열과 경계 내 묶음만으로는 지역 소속을 증명할 수 없다. 시험 중 개별 지점 응답도 함께 확인한다. 재고는 INITIAL의 0, CURRENT의 0과 양수, DELAYED·READ_FAILED의 null을 구분한다. 재고 미확인 상태가 정상 형식이면 응답 검증에는 통과하되 별도로 집계한다.

`seoul.json`과 `daejeon.json`은 지역별 합성 좌표·검색어·지점 ID다. 모의 서버도 이 파일을 읽는다. 로컬 자료를 바꿀 때는 서버를 다시 시작한다. 다른 환경의 공개 지점 자료는 환경변수로 지정하고 파일에는 남기지 않는다.

## 실행 조건

`node run.mjs`를 진입점으로 사용한다. `station.js` 직접 호출이나 임의 k6 CLI 옵션은 지원하지 않는다. 아래 상한은 오실행 방지용이다.

| 환경변수 | 기본값 | 의미 |
|---|---|---|
| STN_URL | http://127.0.0.1:8765 | 경로·쿼리·사용자 정보 없는 주소. 로컬은 127.0.0.1과 포트만 허용 |
| STN_SECONDS | 10 | 구간당 1~60초, 최장 5구간 300초. smoke 제외 |
| STN_SEOUL_BASE / HIGH / PEAK | 1 / 3 / 5 | 각각 STN_SEOUL_ 접두사 사용. 기본 1~8, 증가 목표 최대 9, 급증 최대 10. 순서대로 커야 함 |
| STN_DAEJEON_BASE / HIGH / PEAK | 1 / 3 / 5 | 동일 규칙. 두 지역 합산 최대 20 VU |
| STN_PAUSE_MS | 250 | 요청 간격 100~5000ms, smoke 제외 |
| STN_TIMEOUT_MS | 1500 | 요청 제한 50~5000ms |
| STN_STOP_PERCENT | 15 | 지역별 누적 HTTP·검증 오류율 중단값 1~50%. 시작 2초 후부터 k6 평가 시점에 적용 |
| STN_SEOUL_ID / Q / BOX | seoul.json | 각각 STN_SEOUL_ 접두사 사용. BOX는 남,서,북,동 순서의 숫자 네 개를 쉼표로 구분 |
| STN_DAEJEON_ID / Q / BOX | daejeon.json | 동일 규칙. ID는 해당 지역 번호와 UUIDv7 조합 |

```powershell
$env:STN_SECONDS='5'
$env:STN_SEOUL_HIGH='4'
$env:STN_SEOUL_PEAK='6'
$env:STN_DAEJEON_BASE='2'
node run.mjs regional-isolation
```

외부 실행은 인프라 담당자 승인 후에만 가능하다. 승인된 HTTPS 호스트 주소를 STN_URL에 넣고 STN_APPROVE에 `APPROVED:`와 해당 주소를 공백 없이 이어 쓴다. 두 지역 ID·Q·BOX도 모두 명시해야 한다. 이 문자열은 실수 방지용이며 실제 승인을 대신하지 않는다. 리디렉션은 따라가지 않는다. 승인 후에도 smoke를 먼저 실행한다. 잘못된 지역 데이터, 비정상 오류 증가, 운영 담당자의 중단 요청 시 즉시 중단한다. 시험 후 전용 셸을 닫아 설정을 폐기한다.

## 결과 해석

실행별로 `results/<시작시각>-<시나리오>.json`을 저장하고 터미널에는 지역별 구간 요약을 출력한다. Git에서 결과와 도구를 제외한다. 임시 시계열 파일은 분석 후 삭제한다. 비정상 종료하면 남을 수 있으므로 공유 전 확인한다. 종료 코드가 0이 아니거나 missing이 있으면 완주 결과와 구분한다. 중단된 구간의 RPS는 비교하지 않는다.

- startedAt과 endedAt은 실행기 기준 UTC, firstSampleApprox는 첫 요청의 추정 시작 시각이다. phases의 순서와 phaseSeconds로 Grafana의 CPU·메모리, HPA Pod 수, 노드 증설 시각과 대조한다.
- metrics 키는 `지역/구간/API`다. all은 같은 지역과 구간의 세 API 합계다. avgMs, p95Ms, p99Ms는 완료된 요청의 k6 HTTP duration이며 백분위는 최근접 순위법을 쓴다. RPS는 표본 수를 구간 초로 나눈 값이다. smoke에서는 실행기 전체 경과 시간을 쓴다.
- httpFailureRate는 200 이외 응답과 전송 실패 비율이다. validationSuccessRate는 200 응답 중 계약 검증 통과 비율이며 200 응답이 없으면 null이다. timeouts는 제한 시간 초과 건수다. reasons에서 실패 유형을 확인한다.
- concurrentVUs는 각 요청 시작 시 k6가 보고한 전체 활성 VU 수의 초별 최댓값이다. 요청 사이의 순간 변화는 놓칠 수 있다. activeWorkers는 구간에 응답 표본을 남긴 고유 VU 수이며 순간 동시 접속 수와 다르다. vuPlan의 목표와 timeline의 지역별 초 단위 관측 VU를 같이 본다. inventory는 지역/구간/API/상태별 관측 지점 건수다. 같은 지점의 반복 조회를 포함한다.
- `002/baseline/search`와 `002/seoul-rise/search`, `002/seoul-spike/search`, `002/recovered/search`를 비교한다. 대전 VU가 일정할 때 p95 차이(ms), RPS 변화율, 오류율 차이(%p)를 기록한다. 반대 방향은 서울 baseline과 daejeon-rise를 비교한다.
- recoverySeconds는 기본 부하로 복귀한 뒤 지역별 초 단위 p95가 기준 구간 p95 이하이고 오류가 없는 상태가 2초 연속 관측된 첫 시점이다. 미관측이면 null이다. 탐색용 수치로 합격 기준이 아니며 저표본에서는 반복 시험이 필요하다.

## 실환경 시험 기록 양식

실행 전 승인 대상·시간, 실제 지역별 지점, Gateway 경로, WAF 한도, 합의한 부하·중단·성능 기준, 관측 대시보드와 담당자를 확인한다. 실제 시험 후 기본 용량과 서비스 복원을 확인한다.

| 일시·승인자 | 환경·버전 | 시나리오·구간 | 지역·API | 표본·VU·RPS | 평균/p95/p99(ms) | HTTP 실패·검증 성공·타임아웃 | 회복 초 | CPU·메모리·Pod·노드 | 중단 사유·복원·결과 파일 |
|---|---|---|---|---|---|---|---|---|---|
| 미실시 | | | | | | | | | |


## 로컬 모의 검증 기록

2026-12-28 04:30 UTC · 인프라 develop bc13212 · Windows / Node 24.22.1 / k6 2.4.0. 구간당 2초, 요청 대기 120ms, 양쪽 기본 1·증가 목표 3·급증 5 VU. 정상 6종 합계 989건이 모두 통과했다. Smoke 6, Load 34, Stress 296, Spike 236, 지역 격리 249, Recovery 168건이다.

| 지역 격리 구간 | 서울 관측 VU / RPS / p95(ms) | 대전 관측 VU / RPS / p95(ms) |
|---|---|---|
| 기본 | 1 / 8.5 / 2.09 | 1 / 8.5 / 2.32 |
| 서울 증가 | 2 / 12 / 1.60 | 1 / 8 / 2.00 |
| 서울 급증 | 5 / 42 / 2.45 | 1 / 8 / 2.12 |
| 대전 증가 | 1 / 8.5 / 3.62 | 2 / 13 / 1.70 |
| 복귀 | 1 / 8 / 1.60 | 1 / 8 / 1.90 |

지역 격리 시험의 HTTP 실패·검증 실패·시간 초과는 모두 0건이다. 서울 급증 시 전체 동시 VU 최댓값은 6이었다. 복귀 구간은 2초로 짧아 회복 여부는 참고용이다. 서울 급증 중 대전의 관측 VU가 1로 유지되는지와 지표 분리 동작을 확인한 결과다. 동일 프로세스가 두 지역을 모의하므로 실제 지역 격리 성능이나 AWS 회복 시간은 판단할 수 없다.

별도 응답 11종 중 빈 목록·묶음·실제 0대·초기 0대·지연·조회 실패는 정상 형식으로 통과했다. 지연인데 수량이 0인 응답, 잘못된 구조, HTTP 503, 지역 혼입, 시간 초과는 각각 6건 모두 검출했다. 잘못된 설정 10종도 요청 전에 거절했다.
