<div align="center">

<img src="docs/assets/infra-overview.png" alt="모두타 인프라 v2 · 서울과 대전이 대여 서비스의 기본 설정을 함께 사용합니다." width="100%">

**모두타 인프라**는 공공자전거 통합 플랫폼의 AWS 자원과 지자체별 서비스 배포 설정을 관리합니다.<br>
서울과 대전이 같은 서비스 설정을 공유하고, 각 지역에서 달라지는 값만 따로 관리합니다.

[**폴더 구조와 파일별 역할**](docs/infra-v2.md) · [**구조도 PDF**](docs/MoDuTa-Infra-Structure-v2.pdf) · [배포 순서](#배포-순서) · [협업 규칙](https://github.com/MoDuTa/.github/blob/main/CONTRIBUTING.md)

</div>

## 어디를 수정하나요?

아래 경로는 **v2 설계 기준**입니다. Terraform과 Kustomize 설정은 구현 예정입니다.

| 작업 | 수정할 경로 | 확인할 내용 |
| --- | --- | --- |
| 모든 지역의 대여 서비스 상태 검사 변경 | `kubernetes/base/rental/deployment.yaml` | 기본값을 쓰는 모든 지역에 반영되는지 |
| 서울의 대여 서비스 버전만 변경 | `kubernetes/overlays/seoul/kustomization.yaml` | 대전의 배포 설정이 그대로인지 |
| 대전 대여 API 경로 변경 | `kubernetes/overlays/daejeon/patch-ingress.yaml` | 대전의 대여 서비스로 연결되는지 |
| 새 지자체 추가 | `kubernetes/overlays/`와 `argocd/apps/` | 기존 지역 영향과 노드 여유 용량 |

## 배포 순서

1. **Terraform**으로 사전 검증용 `sandbox`와 실제 시연용 `demo` 환경을 분리합니다.
2. **Kustomize**로 서비스 기본 설정과 지역별 변경값을 합칩니다. PR에서 각 지역의 최종 YAML을 비교합니다.
3. **Argo CD**는 배포 연동 후 `main`에 반영된 설정을 읽어 해당 지역의 EKS 네임스페이스에 적용합니다.

## 협업과 검증

`develop`에서 작업 브랜치를 만들고 `develop`으로 PR을 엽니다. 리뷰어 1명 이상의 승인과 필수 검사 통과, 리뷰 의견 해결 후 Squash merge합니다. 배포 승인은 별도 `develop → main` PR에서 진행합니다.

- 문서 작업 예시 · `docs/infra-v2` · `docs: 지자체별 배포 구조 정리`
- 관련 이슈는 PR 본문에서 연결합니다. WBS·Jira 링크는 필요한 경우에만 첨부합니다.
- 현재 [관리자 웹 Helm 차트](https://github.com/MoDuTa/infra/tree/develop/charts/admin-web)와 [검사 워크플로](https://github.com/MoDuTa/infra/blob/develop/.github/workflows/admin-web-helm.yml)는 검증용입니다. v2 배포에는 Kustomize를 사용합니다.

이전 논의는 [도시별 배포 전략 초안](https://github.com/MoDuTa/infra/blob/7f48fcc34d909b5fa04533a989600ae5b268f220/docs/deployment.md)과 [협업 규칙 개정 기록](https://github.com/MoDuTa/.github/pull/1)에서 확인할 수 있습니다.
