# #33 1차 · 대여소 조회

Linux 또는 WSL의 Bash, Git, Docker Engine + Compose v2 환경에서 인프라 저장소 루트 기준으로 실행한다. 같은 명령을 CI에서도 사용할 수 있다. 백엔드 저장소는 별도로 체크아웃하고 신뢰하는 커밋을 지정한다. 이미지와 Gradle 의존성 다운로드가 필요하다.

```bash
BACKEND_REPO=/absolute/path/to/backend BACKEND_REF=42cf875320f249d9c3bf247b041dfbb6ad592545 bash tests/integration/run.sh
```

매 실행마다 백엔드 커밋을 임시 폴더로 추출하고 Station JAR과 이미지를 한 번 빌드한다. #32의 PostgreSQL과 Kafka 설정을 재사용한다. 외부 공개 포트 없이 독립된 네트워크에서 Redis와 두 Station 인스턴스를 함께 실행한다. DB, Redis, Kafka 준비 및 Flyway 테이블 생성 후 시험 데이터를 넣는다. 종료 시 프로젝트 컨테이너, 볼륨, 임시 Station 이미지와 소스를 정리한다. 빌드 캐시 및 공용 기반 이미지는 유지한다.

- 서울 001 시청 시험소 4대, 대전 002 둔산 시험소 2대. 각 지역 스키마와 Redis 상태 키를 분리한다.
- 실제 Station 준비 확인 후 지도, 검색, 상세를 호출한다. #28 응답 규격과 대여소 ID, 이름, 재고, 지자체명, 운영 상태(OPERATING), 안내(NORMAL), 반납 가능 여부(true)를 대조한다. STATION 6건과 종료 코드 0을 함께 확인한다.
- Gateway 호출 헤더와 Tenant 상태는 백엔드 로컬 계약에 맞춘 시험값이다. 실제 Gateway 라우팅, Tenant 연동, Kafka 이벤트 처리, 웹·AI, 부하 및 AWS는 검증하지 않는다.
- 실패 시 출력된 프로젝트명으로 정리 전에 별도 터미널에서 `docker logs <컨테이너명>`을 확인한다. DB 대기 실패는 스키마 초기화와 Flyway, 준비 실패는 Station 기동, HTTP 오류는 내부 호출 규격과 Redis 키를 확인한다. 민감한 로그는 공유하지 않는다.

## 모의 검사

Node.js 16.17 이상에서 `node tests/integration/probe.mjs --mock`으로 검사기만 확인한다. `--mock mixed`, `--mock empty`, `--mock zero`는 각각 타 지역 응답, 빈 결과, 예상 재고 불일치로 실패해야 한다. MOCK 결과는 통합 성공으로 집계하지 않는다.

## PR 검증

`node tests/integration/verify.mjs`는 모의 조회 6건과 지자체명 교차, 운영 중지, 안내 및 반납 가능 여부 불일치 등 오류 11건을 검사한다. Station Compose verification 워크플로는 이 검사 후 고정된 백엔드 커밋으로 실제 조회를 실행한다. 실패하면 정리 전에 최근 서비스별 로그에서 예외 유형과 기동 상태만 추려 출력한다. 성공 시 프로젝트 컨테이너, 볼륨, 네트워크 및 임시 이미지가 남지 않았는지 확인한다.
