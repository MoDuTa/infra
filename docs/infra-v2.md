# 모두타 인프라 폴더 구성안 v2

> 이전 설계를 보존한 문서입니다. 아래 sandbox 별도 계정 시험안은 폐기했습니다. [현행 v3](infra-v3.md)에서는 sandbox를 로컬 검증에만 사용합니다.

[저장소 소개](../README.md) · [폴더 구조도 PDF · 2쪽](MoDuTa-Infra-Structure-v2.pdf) · [지역별 파일](#지역별-파일) · [변경 검증](#변경-검증)

클라우드 아키텍처 v0.34에 맞춘 폴더 구성안입니다. 서울의 대여 서비스만 새 버전으로 바꿀 때는 서울 설정에서 이미지 태그만 수정합니다. 대전과 중앙 서비스의 설정은 그대로 둡니다.

## 전체 구조

| 경로 | 역할 |
| --- | --- |
| `terraform/` | AWS 네트워크, EKS와 데이터 저장소 등 인프라를 코드로 정의합니다. |
| `kubernetes/common/` | 관리자 웹, Spring Cloud Gateway, 중앙 Rental, Billing, Payment 등 공통 서비스를 배포합니다. |
| `kubernetes/base/rental/` | 지역별로 배포할 대여·반납 서비스의 공통 실행 규칙을 둡니다. |
| `kubernetes/base/station/` | 지역별 대여소 조회 서비스의 공통 실행·확장 규칙을 둡니다. |
| `kubernetes/overlays/seoul/` | 서울에서 사용할 서비스와 네임스페이스, 노드 조건, 이미지 태그를 지정합니다. |
| `kubernetes/overlays/daejeon/` | 대전에서 사용할 서비스를 선택하고 대전 고유의 값만 지정합니다. |
| `kubernetes/ai/` | 수요 예측과 마일리지 추천 서비스가 읽을 모델 경로를 지정합니다. |
| `kubernetes/ingress/` | 내부 ALB에서 API 요청과 웹 페이지 요청을 구분할 Ingress를 둡니다. |
| `kubernetes/monitoring/` | Prometheus 지표 수집과 Grafana 대시보드를 설정합니다. |
| `argocd/apps/` | 각 지자체의 배포 설정 경로와 대상 네임스페이스를 연결합니다. |
| `.github/workflows/` | PR에서 Terraform과 중앙·지역별 최종 YAML을 검사합니다. |
| `scripts/` | 초기 설치와 배포 후 응답 확인을 자동화합니다. |
| `docs/` | 구성안과 배포·복구 절차를 기록합니다. |

**공통으로 한 번 배포하는 서비스**는 `common/`에 둡니다. **같은 정의를 여러 지역에 각각 배포하는 서비스**는 `base/`에 두고 각 지역의 `overlays/`에서 필요한 항목만 선택합니다.

중앙 Rental은 전국 중복 대여 여부를 확인합니다. Billing은 이용권과 미납 청구를 관리하고, Payment는 결제 승인·취소·환불을 처리합니다. 대여·반납은 각 지역의 Rental이 담당합니다.

## 지역별 파일

아래 경로는 `kubernetes/` 기준입니다. Kustomize가 기본 YAML에 지역별 변경값을 적용해 최종 YAML을 만듭니다. 두 곳에서 같은 필드를 지정하면 지역별 값이 우선합니다.

| 파일 | 담당하는 설정 |
| --- | --- |
| `base/rental/kustomization.yaml` | 지역 Rental의 Deployment와 Service를 묶습니다. |
| `base/rental/deployment.yaml` | 기본 이미지, 컨테이너 포트, 준비 상태 검사와 배포 규칙을 정합니다. |
| `base/rental/service.yaml` | 서비스 포트와 요청을 받을 Pod의 선택 조건을 정합니다. |
| `overlays/seoul/kustomization.yaml` | 사용할 기본 폴더와 서울 네임스페이스를 지정하고 이미지와 패치를 연결합니다. |
| `overlays/seoul/patch-node.yaml` | 서울 워커 노드를 선택할 라벨 조건을 추가합니다. |
| `ingress/api.yaml` | 내부 ALB에서 `/api` 경로를 `Prefix`로 매칭해 Spring Cloud Gateway에 연결합니다. |
| `ingress/web.yaml` | 같은 ALB에서 API 경로를 먼저 평가한 뒤 기본 경로 `/`를 Next.js에 연결합니다. |
| `common/gateway/routes.yaml` | Spring Cloud Gateway가 지자체 코드와 업무 경로에 따라 중앙 또는 지역 Service를 선택하도록 설정합니다. |

대전은 `overlays/daejeon/`에서 동일한 `../../base/rental`을 참조합니다. 대전만의 변경 사항이 없다면 그 항목의 패치 파일은 필요하지 않습니다.

API와 웹 Ingress는 각각 대상 Service와 같은 네임스페이스에 두고 [내부 ALB 하나를 공유](../README.md#내부-alb-하나를-공유하는-기준)합니다. 예를 들어 서울 대여 요청 `/api/t/001/rentals`는 공통 API Ingress를 통해 게이트웨이에 도달합니다. 게이트웨이가 `001`과 `rentals`를 보고 서울 네임스페이스의 Rental Service로 보냅니다.

### 서울 대여 서비스의 설정 예시

아래는 `overlays/seoul/kustomization.yaml`에서 대여 서비스만 선택한 예시입니다. 이미지 이름과 태그는 설명용이며 실제 배포 전 확정합니다.

```yaml
apiVersion: kustomize.config.k8s.io/v1beta1
kind: Kustomization
namespace: seoul
resources:
  - ../../base/rental
images:
  - name: rental
    newTag: "a1b2c3d"
patches:
  - path: patch-node.yaml
```

`images.name`은 기본 Deployment의 이미지 이름과 일치해야 합니다. `patch-node.yaml`은 서울 Rental의 Deployment를 대상으로 합니다. `argocd/apps/seoul.yaml`은 `kubernetes/overlays/seoul`을 읽어 서울에 배포합니다.

## Terraform 환경과 모듈

`sandbox`와 `demo`는 AWS 계정과 용도가 다른 실행 환경입니다. 서울과 대전은 한 EKS 클러스터에서 각각 서비스를 운영하는 지자체입니다.

| 경로 | 역할 |
| --- | --- |
| `terraform/bootstrap/` | 공유 상태 저장소가 없을 때 최초 한 번 준비합니다. |
| `terraform/environments/sandbox/` | 코드 동결 전에 별도 계정에서 필요한 자원만 제한적으로 시험합니다. |
| `terraform/environments/demo/` | 코드 동결 후 시연 계정에 전체 환경을 구축하고 통합 테스트를 진행합니다. |
| `terraform/modules/` | 두 환경에서 재사용하는 자원별 코드를 관리합니다. |

환경별 `main.tf`에서 필요한 모듈을 연결합니다. `variables.tf`는 입력값, `outputs.tf`는 출력값, `backend.tf`는 상태 저장 위치를 정의합니다. 두 환경은 자격 증명과 상태를 분리하고, 배포 계획도 각 환경에서 새로 생성합니다.

| `terraform/modules/` 하위 폴더 | 정의하는 자원 |
| --- | --- |
| `network/` | VPC, 서브넷, 라우팅, 보안 그룹 |
| `iam/` | 배포 작업과 서비스 실행에 필요한 접근 권한 |
| `eks/` | EKS 클러스터와 역할별 워커 노드 그룹 |
| `rds/` | PostgreSQL 데이터베이스 |
| `redis/` | 대여소 현황 조회용 캐시 |
| `kafka/` | 반납 이벤트용 EC2와 [작업 시간 외에도 보관하는 gp3 볼륨](../README.md#비용-관리) |
| `ecr/` | 서비스별 컨테이너 이미지 저장소 |
| `s3/` | 지역별 AI 모델 저장 버킷 |
| `gateway/` | CloudFront에 연결할 AWS WAF 웹 ACL과 내부 ALB를 가리키는 VPC 오리진 |

## 변경 검증

구현 후 `.github/workflows/manifests-check.yml`에서 PR 변경 전후의 중앙·지역별 최종 YAML을 생성하고 비교합니다. 아래 명령은 저장소 루트에서 설정 파일이 준비된 뒤 실행할 예시입니다.

```sh
kubectl kustomize kubernetes/common
kubectl kustomize kubernetes/overlays/seoul
kubectl kustomize kubernetes/overlays/daejeon
```

| 작업 | PR에서 확인할 결과 |
| --- | --- |
| 공통 상태 검사 주기 변경 | 모든 지역을 비교합니다. 기본값을 따르는 지역은 주기가 바뀌고, 직접 지정한 지역은 기존 값을 유지합니다. |
| 서울 이미지 태그만 변경 | 서울 Rental 태그만 바뀌고 중앙과 대전의 최종 YAML은 동일해야 합니다. |
| 지역 추가 | 새 overlay와 Argo CD Application을 연결하고 게이트웨이에 해당 지자체 경로를 추가합니다. 기존 경로와 지역별 설정이 유지되는지 확인합니다. |

배포 연동 후에는 `develop → main` PR로 승인한 설정을 Argo CD가 EKS에 동기화합니다. 승인한 커밋이 `Synced`이고 리소스가 `Healthy`이며 새 Pod가 목표 수만큼 `Ready`인지 확인합니다. 이어서 `scripts/smoke-test.sh`로 관리자 웹과 중앙·지역별 API의 실제 응답을 확인합니다.

[Kustomize의 기본 구성과 지역별 재정의](https://kubernetes.io/docs/tasks/manage-kubernetes-objects/kustomization/#bases-and-overlays) · [Argo CD의 Kustomize 연동](https://argo-cd.readthedocs.io/en/stable/user-guide/kustomize/)
