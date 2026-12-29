# 관리자 인증과 권한 연동 검증 (#33 2차)

## 실행

Linux/WSL에서 Bash, Git, OpenSSL, Docker Engine 및 Docker Compose v2가 필요하다. 두 저장소를 로컬에 받아 두고 인프라 루트에서 실행한다. 지정 커밋이 로컬에 있어야 한다. 이미지를 처음 빌드할 때 인터넷 연결이 필요하다.

```bash
export BACKEND_REPO=/absolute/path/to/backend
export WEB_REPO=/absolute/path/to/admin-web
export BACKEND_REF=105c9fcdb684a71164d570f892f9659fd77db415
export WEB_REF=480393b7d4c9661ef7b2e3282fa7b09499fee038
bash tests/auth/run.sh
```

REF 생략 시 각 저장소 HEAD를 사용한다. 추적되지 않은 파일과 미커밋 변경은 포함되지 않는다. CI는 auth-compose.yml에 고정한 SHA를 사용한다.

## 실제 연결 범위

1차 Compose의 PostgreSQL, Redis, Kafka 정의를 재사용하며 프로젝트 이름과 저장 공간은 실행마다 분리한다. 백엔드 local.yaml과 관리자 웹 로컬 모드의 루프백 주소를 유지하기 위해 DB 컨테이너의 네트워크 네임스페이스를 공유한다. 외부 포트를 게시하지 않는다.

- Playwright Chromium → 관리자 웹(3000) → Gateway(8080) → Account(8201), Tenant(8202)
- Gateway의 역할 검사와 Tenant의 관할 검사는 같은 내부 네트워크에서 별도 API 클라이언트로 대조한다.
- Flyway가 만든 스키마에 서울·대전 시험 지자체와 일반 관리자 계정을 넣는다. 비밀번호와 서명 키는 실행별로 생성한다. 가입·지자체 등록 절차, 외부 인증, 운영 배포는 검증 대상에서 제외한다.

관리자 웹은 단일 인스턴스로 실행하며 `ADMIN_SESSION_REDIS_URL`을 설정하지 않아 웹 세션을 프로세스 메모리에 저장한다. 관리자 웹의 Redis 세션 공유와 다중 인스턴스 간 세션 유지·로그아웃 전파는 후속 검증 대상이다.

| ID | 통과 기준 |
|---|---|
| INT-001 | 관리자 웹 로그인 후 소속과 역할이 일치하고 세션 조회 성공 |
| INT-002 | 시험 계정의 `central_account.login_session`이 로그인 후 1건, 로그아웃 후 0건이며 이전 화면의 세션 확인 요청이 401 |
| INT-003 | 다른 브라우저 컨텍스트에서 같은 계정 로그인 후 이전 세션 401, 새 세션 200 |
| INT-004 | 서울 관리자가 서울 상세 조회 200, 대전 상세 조회 403 `TNT_TENANT_SCOPE_DENIED` |
| INT-005 | 동일 브라우저에서 서울 로그아웃 후 대전 로그인, 화면과 세션이 대전으로 바뀌고 이전 소속 표시 제거 |
| INT-006 | 지자체 일반 관리자의 중앙 지자체 목록 요청 403 `GWY_FORBIDDEN` |

## 결과 해석

각 실제 검증은 REAL INT-번호 OK로 기록한다. 테스트 데이터는 합성이며 모의 Gateway나 모의 응답을 사용하지 않는다. 실행되지 않은 항목은 성공으로 집계하지 않는다. 계정 전환은 관리자 홈과 세션 범위이며 모든 업무 화면의 캐시 검증을 포함하지 않는다.

준비 실패 시 포트별 기동 결과와 서비스별 오류 유형을 확인한다. 실행 종료 시 전용 컨테이너·볼륨·네트워크와 임시 이미지를 제거한다. 공유 빌드 캐시와 기반 이미지는 유지한다. 기존 Station 검증은 별도 워크플로로 계속 실행한다.
