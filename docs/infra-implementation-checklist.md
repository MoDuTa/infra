# 인프라 구현 체크리스트

[PR #8의 2차 리뷰](https://github.com/MoDuTa/infra/pull/8#pullrequestreview-6406096125)에서 나온 다섯 가지 확인 사항이다. 각 기능을 구현할 때 담당자와 최신 명세를 대조하고, 검증 결과와 PR 링크를 남긴 뒤 체크한다. 관리자와 운영진의 접속 IP 허용 목록은 도입하지 않는다.

## CloudFront 및 Gateway 구성 시

- [ ] **P2 · [공개 지도와 검색 응답 분리](https://github.com/MoDuTa/infra/pull/8#discussion_r4974019343)** — 공개 응답의 공유 캐시를 끄거나 캐시 키에 `X-Tenant-ID`와 결과에 영향을 주는 지도·검색 조건을 포함한다. 같은 URL에 서울과 대전 헤더를 번갈아 보내 각 지자체의 결과만 반환되는지 확인한다.
- [ ] **P2 · [로그인과 인증번호 요청 한도](https://github.com/MoDuTa/infra/pull/8#discussion_r4974019367)** — CloudFront 원본 요청 정책에 `CloudFront-Viewer-Address`를 포함하고 Gateway까지 전달되는지 확인한다. 신뢰한 경로의 사용자 IP를 기준으로 출발지 포트가 달라도 같은 한도에 합산하는지 시험한다. WAF의 과다 호출 차단 및 외부 단말 API 차단과 구분해 시험한다.

## 백엔드 연동 시

- [ ] **P2 · [청구 업무별 권한](https://github.com/MoDuTa/infra/pull/8#discussion_r4974019350)** — `/api/ops/billing`에서 중앙 MASTER의 미배정 목록 조회·배정·재배정, 청구 담당자의 본인 배정 건 처리, 타 담당자 배정 건 거절과 ROOT 단독 처리 거절을 검증한다. 운영진 IP 관련 참조는 D-GWY-07·16과 공통 규격 2장, 단말 경로는 D-GWY-15로 대조한다.
- [ ] **P3 · [지자체 상태 캐시](https://github.com/MoDuTa/infra/pull/8#discussion_r4974019358)** — F-TNT-13·D-TNT-14와 공통 규격 5장을 확인한다. Redis의 지자체 상태는 Tenant만 갱신하고 공개 지도는 이를 참고한다. 대여·이용권 구매는 각각 Rental·Billing이 보유한 사본을 기준으로 판단하는지 확인한다.

## Kustomize와 Argo CD 도입 시

- [ ] **P3 · [신규 배포 경로 검사](https://github.com/MoDuTa/infra/pull/8#discussion_r4974019373)** — 기존 경로는 변경 전후 렌더링 결과를 비교한다. Git에서 새로 추가된 경로는 변경 후 렌더링과 Argo CD의 `spec.source.path` 연결을 확인한다. 기존 경로 누락, 렌더링 실패, 빈 결과는 모두 검증 실패로 처리한다.
