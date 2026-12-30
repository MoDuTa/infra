# EKS 워커 용량과 Pod 배치 검토안

2026-12-28 · WBS 4.3.1.2.2 및 4.3.1.2.5 · demo 서울 리전 · develop `8cc495d` · **실측 전 가정**

**기본 워커 5대에서는 중앙 워커에 CPU 1,100m와 메모리 3,072Mi가 부족하다.** 현재 가정으로는 모든 서비스를 동시에 배치할 수 없다. 기존 EC2 사양과 신청 견적을 유지하고, 승인된 시험일에 기본 구성부터 측정한다. 이번 설계와 모의 검증에서는 워커 수와 배포 설정을 바꾸지 않는다.

## 신청 구성과 비교 범위

아키텍처 v0.45의 서울 리전 demo를 기준으로 하며 개인 프리티어는 사용하지 않는다. `central`·`seoul`·`daejeon`·`platform` 워커는 `t3.large`, `ai` 워커는 `t3.medium`이다. 별도 Kafka 전용 EC2는 `t3.medium` 1대다.

| 구분 | EKS 워커 | Kafka 포함 EC2 | 판단 기준 |
| --- | ---: | ---: | --- |
| 구축·통합 기본 | 5대 | 6대 | 그룹마다 1대로 시작한다. 중앙은 상시 요청량이 가용량을 초과한다. |
| 중앙 2대 비교 | 6대 | 7대 | 중앙만 2대로 가정한다. 균등 배치 시 상시 요청량을 수용하지만 고가용성은 검증되지 않았다. |
| 부하·복구 상한 | 10대 | 11대 | 그룹당 최대 2대다. 실제 대수는 시험 범위와 승인에 따라 정한다. |

[신청서 v3의 비용 기준](../README.md#비용-관리)은 구축·통합 54시간과 부하·복구 18시간을 합쳐 **72시간, 세전 267.78 USD**다. 1월 19~20일 부하·복구 18시간 동안 최대 추가 5대 × 18시간 = 90 워커·시간이 이미 포함돼 있다. 중앙 2대는 용량 차이를 살피기 위한 비교안으로, 증설을 승인하거나 비용을 별도로 가산하지 않는다. 최대 대수까지 자동 확장하거나 고정 운영한다고 가정하지 않는다.

## 대상과 전제

[배포 단위](service-inventory.md)와 [배포 코드](../scripts/gitops/catalog.py)에서 중앙 백엔드 12종, 지역 백엔드 7종씩 두 지역, 관리자 웹 1종을 읽는다. 백엔드 이미지 19종을 26개 단위로 배포한다. 웹을 합쳐 27개 단위의 상시 Pod가 54개다. DB를 사용하는 25개 단위의 Flyway Job은 올라오는 동안만 따로 계산한다.

| 워커 라벨 | 네임스페이스 | 배치 대상 | 상시 Pod |
| --- | --- | --- | ---: |
| central | central | gateway, account, tenant, policy, notification, billing, payment, settlement, mileage, statistics, simulator, rental-central, admin-web | 13 × 2 = 26 |
| seoul | region-001 | rental-regional, station, bike, integration, field-ops, report, prediction | 7 × 2 = 14 |
| daejeon | region-002 | 서울과 동일한 지역 이미지 7종, 대전 설정 | 7 × 2 = 14 |
| ai | ai 예정 | ai-inference 1개 가정, 배포 단위와 복제본 수 미확정 | 1 |
| platform | kube-system, argocd, monitoring 등 | ALB Controller 2개, Argo CD 7개, Prometheus·Grafana·Autoscaler·Vault·VSO·Zipkin 각 1개 가정 | 15 |

상시 Pod는 **54 + 1 + 15 = 70개**로 가정했다. 일시적인 Flyway, 시스템용으로 남겨 둔 Pod 슬롯과 Kafka 전용 EC2 1대는 제외한다. [AI 검증용 이미지](../argocd/README.md) `average`·`models`와 카탈로그의 모델 키 `seoul`·`daejeon`·`recommendation`은 Pod 개수를 정하지 않는다. AI와 플랫폼에 포함한 도구는 일부가 향후 도입 후보이며 HA 구성·추가 수집기·사이드카가 생기면 다시 계산한다. 실제 등록된 지자체 번호가 바뀌면 네임스페이스와 구독, 승인 목록도 대조한다.

- 배포 단위마다 `moduta.io/role`을 고정한다. 다른 그룹의 빈 용량으로 부족분을 상쇄하지 않는다. 서울·대전은 이미지가 같아도 배치와 데이터 경계를 각각 유지한다.
- 두 복제본에는 호스트 이름 기준 `maxSkew=1`, `ScheduleAnyway`를 제안한다. Gateway의 기존 AZ 분산 선호도 유지한다. 두 설정 모두 분산을 보장하지 않는다. 실제 노드와 AZ를 확인한다.
- Gateway 두 개가 서로 다른 AZ에서 Ready가 되기 전에는 부하 시험을 시작하지 않는다. 중앙 워커 두 대 중 한 대를 잃으면 전체 중앙 요청량을 남은 한 대에 수용할 수 없다.
- DB 사용 단위는 같은 역할에 단일 PreSync Job을 둔다. 병렬도와 완료 수는 각각 1이며, 300초 제한과 재시도 0회, `Never`, `HookSucceeded`를 유지한다. 성공 후에만 서비스를 교체한다. DB 단위 복구에서는 Job을 생략한다. Gateway·관리자 웹은 처음부터 Job이 없고 `--restore` 대상에서도 제외한다.
- 기존 `RollingUpdate`는 복제본 2개, `maxSurge=1`, `maxUnavailable=0`을 유지한다. 시험안은 기존 서비스 계정·Secret·승인 조건을 바꾸지 않는다.

## Pod당 요청량과 한도

단위는 CPU 밀리코어(m), 메모리 MiB(Mi)다. ALB Controller·Vault·VSO·Zipkin·Prometheus·Grafana는 저장소 설정을 사용하고 나머지는 측정 시작점으로 제안한다. 플랫폼 항목별 값은 [산정 코드](../scripts/gitops/capacity.py)의 PLATFORM과 JSON의 rows에 있다.

| 대상 | 요청 CPU | 요청 메모리 | CPU 한도 | 메모리 한도 |
| --- | ---: | ---: | ---: | ---: |
| 일반 Java 서비스 | 100 | 384 | 500 | 768 |
| Gateway | 150 | 384 | 750 | 768 |
| 서울·대전 Rental | 100 | 512 | 500 | 768 |
| 관리자 웹 | 100 | 256 | 500 | 512 |
| Flyway Job | 200 | 384 | 500 | 768 |
| AI 추론 | 500 | 2,048 | 1,000 | 2,560 |
| ALB Controller | 100 | 200 | 200 | 500 |
| Zipkin | 100 | 512 | 500 | 1,024 |
| Prometheus | 250 | 1,024 | 750 | 2,048 |
| Grafana | 100 | 256 | 500 | 512 |
| kube-state-metrics (선택) | 50 | 128 | 200 | 256 |

승인된 시험일에 JVM 힙 외 메모리·기동 피크, AI 모델 적재량, Prometheus 수집량도 측정한다. CPU 한도에 따른 throttling과 시작 프로브 실패, 메모리 한도에 따른 OOMKilled를 함께 본다. 예를 들어 중앙의 메모리 한도 합은 19,456Mi로, 2대의 가정 가용량 13,312Mi를 초과한다. 요청량 수용만으로 최대 사용 시 안정성을 보장할 수 없다.

### 지표 수집기 선택

[모니터링 산정표](monitoring-prometheus-grafana.md#플랫폼-자원)와 산정 JSON의 monitoring을 대조한다. 기존 가정 두 개를 그대로 구현해 기본 70개를 유지하며 상태 수집기를 추가하는 선택안은 71개다. 아래 표와 기존 교체 분석은 기본안이다. 상태 수집기 포함 시 플랫폼 1대에 100m·2,416Mi·13슬롯이 남아 Controller 또는 Zipkin 한 개만 더 겹쳐도 CPU 여유가 없다.

## 노드별 용량 계산

[Terraform 노드 그룹](../terraform/modules/eks/node-groups.tf)의 5개 그룹은 각각 최소 1대, 초기 희망 1대, 최대 2대다. 생성 후 실제 희망 수량은 별도 확인한다. [인스턴스 제원](https://docs.aws.amazon.com/ec2/latest/instancetypes/gp.html)과 [일반 보조 IPv4 구성](https://docs.aws.amazon.com/eks/latest/best-practices/vpc-cni.html)을 가정했다. 대략적인 슬롯 상한은 ENI 수 × (ENI당 IPv4 수 − 1) + 2다.

| 워커 | 원본 CPU / 메모리 / 슬롯 | 한 대당 유보 | 한 대당 배치 예산 |
| --- | --- | --- | --- |
| t3.large | 2,000m / 8,192Mi / 35 | 400m / 1,536Mi / 6 | 1,600m / 6,656Mi / 29 |
| t3.medium · AI | 2,000m / 4,096Mi / 17 | 400m / 1,024Mi / 6 | 1,600m / 3,072Mi / 11 |

유보량에는 OS·kubelet과 CNI·kube-proxy·Pod Identity 등 시스템 Pod 및 여유분을 묶었다. 실제로는 각 노드의 allocatable에서 시스템 Pod 요청량과 운영 여유를 한 번만 뺀다. 이미 allocatable에서 차감된 예약량을 다시 빼지 않는다. 실제 maxPods와 CNI 설정, 서브넷 잔여 IP도 비교한다.

모든 수치는 순서대로 CPU(m) / 메모리(Mi) / Pod 슬롯(개)이다. 5대는 전 그룹에 1대씩, 6대는 중앙에만 2대, 10대는 전 그룹에 2대씩 배정한다.

| 그룹 | 상시 요청 합 | 1대일 때 잔여 | 2대일 때 워커별 잔여 |
| --- | --- | --- | --- |
| 중앙 | 2,700 / 9,728 / 26 | **−1,100 / −3,072 / 3** | 각 250 / 1,792 / 16 |
| 서울 | 1,400 / 5,632 / 14 | 200 / 1,024 / 15 | 각 900 / 3,840 / 22 |
| 대전 | 1,400 / 5,632 / 14 | 200 / 1,024 / 15 | 각 900 / 3,840 / 22 |
| AI | 500 / 2,048 / 1 | 1,100 / 1,024 / 10 | 첫째 1,100 / 1,024 / 10, 둘째 1,600 / 3,072 / 11 |
| 플랫폼 | 1,450 / 4,112 / 15 | 150 / 2,544 / 14 | 첫째 875 / 4,632 / 21, 둘째 875 / 4,568 / 22 |

코드는 복제본을 두 워커에 번갈아 배치한 예를 계산한다. 한 Pod의 자원을 여러 노드에 쪼개지 않는다. CPU, 메모리, 슬롯을 각각 만족해야 한다. AI 워커 두 대를 확보해도 단일 Pod의 메모리 한계는 그대로다.

## 교체와 복구에서 확인할 사항

- **기본 5대**에서는 중앙만 부족하다. 중앙의 Java Pod 24개 × 384Mi만 해도 9,216Mi다. 우선 라벨과 시험 Pod를 확인한 뒤 전체 기동 범위를 결정한다.
- **중앙 2대인 워커 6대 비교안**에서는 균등 배치 시 상시 요청량, 단일 Job, 신규 Pod 1개를 각각 수용한다. 기본 구성과 비교안 모두 서울·대전은 지역별 워커가 1대여서 Flyway Job 한 개를 띄우면 해당 지역의 추정 CPU 여유가 0m다. 지역 Rental의 새 Pod 두 개가 기존 두 개와 겹치면 추정 메모리 여유도 0Mi다. 한 번에 한 배포 단위부터 검증한다.
- **최대 10대**에서는 각 지역 배치 여유가 늘어난다. 중앙은 여전히 두 대다. Gateway 추가 Pod 1개는 150m가 필요해 250m씩 남은 두 노드에 최대 2개까지 들어간다. 총 500m만 보고 3개를 수용한다고 판단하면 안 된다.
- JSON은 `job`(단일 PreSync), `surge`(+1), `overlapTwo`(+2 중첩), `stressThree`(+3 별도 스트레스)를 각각 계산한다. 모두 동일한 상시 상태를 출발점으로 한다. +3은 일반 롤링 업데이트의 필수 Pod 수가 아니다. [종료 중인 Pod](https://kubernetes.io/docs/concepts/workloads/controllers/deployment/)의 실제 점유 시간과 배치 편향을 측정한다.
- 추가 Pod를 **한 대**에 배치한 뒤의 잔여량은 중앙 2대 중 해당 워커 기준 Flyway 50m / 1,408Mi / 15개, Gateway 100m / 1,408Mi / 15개다. 지역 1대의 경우 Flyway 0m / 640Mi / 14개, Rental 1개 추가 시 100m / 512Mi / 14개다. 지역 2대 중 한 대에 Flyway를 배치하면 해당 워커에 700m / 3,456Mi / 21개가 남는다.
- JSON의 교체 판정은 27개 앱에 한정한다. 별도 민감도 시험에서 AI 추론 Pod가 2개로 겹치면 AI 워커 1대는 1,024Mi가 부족하고 2대에 나누면 들어간다. [ALB Controller](../kubernetes/controller/deployment.yaml)는 플랫폼에 2개를 두며 호스트 분산을 선호한다. `maxSurge=1`로 한 개가 추가되면 플랫폼 1대에 50m / 2,344Mi / 13개가 남는다. [Zipkin 교체](monitoring-zipkin.md)만 중첩하면 50m / 2,032Mi / 13개, 둘 다 겹치면 −50m / 1,832Mi / 12개다. Recreate를 사용하고 작업 시간을 분리한다. 플랫폼 요청·한도 합은 Zipkin 제외 시 1,350m·3,600Mi / 5,350m·7,784Mi, 포함 시 1,450m·4,112Mi / 5,850m·8,808Mi다. 이 결과로 다른 플랫폼 구성 요소의 동시 교체나 장애 복구를 보장할 수 없다.
- Java Pod 모두가 512Mi를 요청하면 지역별 7,168Mi로 한 대당 512Mi가 부족하다. 중앙 2대에는 각 256Mi만 남아 384Mi Job 하나도 추가할 수 없다. 수치를 낮춰 판정을 맞추지 않는다.
- [배포 운영 기준](../argocd/README.md)에 따라 DB 연결은 별도로 본다. 보수적 예시 250 + 17 × 동시 교체 단위 수 + 10에서 한 단위 277개, 두 단위 294개, 세 단위 311개다. 한도 300개와 승인 동시 수를 함께 적용한다. 실측과 승인 없이 동시 배포를 늘리지 않는다.

## 시험 순서와 시간 기록

1. 승인된 시험일에 기본 워커 5대에서 노드별 role·AZ·allocatable·시스템 Pod 점유량·maxPods·CNI 가용 IP를 기록한다. 12월 29일 조기 사용도 해당 일정의 승인부터 확인한다.
2. 시험 Pod로 역할별 배치를 확인한 뒤 [최초 기동 순서](../argocd/README.md#승인-후-최초-기동)에 따라 서비스를 하나씩 기동한다. Pending이면 이벤트에서 CPU·메모리·Pod 슬롯 부족, CNI IP 부족, 라벨·nodeSelector 등 설정 오류를 구분한다. 설정 오류는 원인을 바로잡고 같은 대수에서 재검증한다.
3. 지역별 두 복제본과 Flyway, 단일 롤아웃과 복구를 각각 시험한다. CPU·메모리 피크, OOMKilled, T3 CPU 크레딧, 기동 시간·종료 지연·재시작, DB 연결과 응답 지연을 기록하고 Job과 교체 Pod가 들어갈 여유를 확인한다. 실제 용량 부족이 확인된 그룹만 예산과 승인 범위 안에서 증설을 검토하고 같은 조건으로 다시 측정한다.
4. 1월 19~20일에는 **Gateway 두 Pod가 서로 다른 AZ에서 모두 Ready**인지 확인한다. 워커가 두 대여도 같은 AZ에 놓일 수 있다. 조건을 충족하지 못하면 부하 시험을 보류한다. 시험 후 기본 워커 5대 복귀와 서비스 상태를 확인하고 유형별 대수, 시작·종료 시각과 실제 사용 시간을 기록한다.

## 로컬 검증

저장소 루트에서 기존 GitOps 검증 의존성을 준비한 뒤 실행한다.

```bash
python3 -B scripts/gitops/capacity.py
python3 -B scripts/gitops/capacity.py --preview central/gateway
python3 -B scripts/gitops/capacity.py --preview seoul/rental-regional
python3 -B scripts/gitops/capacity.py --preview seoul/rental-regional --restore
python3 -B -m unittest discover -s scripts/gitops -p 'test_capacity.py' -v
./scripts/check-gitops.sh
```

미리보기는 활성 배포 단위 **한 곳**의 기존 Kustomize patches 뒤에 추가할 항목이다. 단독 배포 파일로 사용할 수 없다. 이 코드는 GitOps 배포 입력을 쓰거나 승인하지 않는다. 전체 검사에서는 기존 합성 배포 자료의 임시 사본에만 시험안을 넣고 Kustomize·OpenAPI·배치 조건을 확인한다. 배포 27건과 복구 25건 각각에서 컨테이너 자원과 호스트 분산 항목만 걷어 내면 원래 렌더링 결과와 같아야 한다. 기본 승인 비활성, `node_data_access = {}`, `github_ecr_publisher = null`을 유지한다. 실측 후 실제 반영은 별도 검토에서 생성기, 계약 검사, 승인 절차와 함께 진행한다.
