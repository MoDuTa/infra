# EKS 노드 그룹별 데이터 접근

[환경 입력](../../README.md#노드-그룹별-데이터-접근) · [EKS 워커](../eks/README.md#워커와-워크로드-배치) · [정책 테스트](tests/grants.tftest.hcl) · [승인 후 점검](../../../docs/infra-implementation-checklist.md#노드-그룹별-데이터-접근)

**sandbox와 demo 모두 `node_data_access = {}`가 기본값이다.** 데이터 접근 전용 노드 SG와 추가 데이터 서비스 수신 규칙은 0개다. 서비스별 운영 접근 목록은 협의 중이다. 기존에 별도 승인한 수동 SG는 유지한다. [내부 ALB](../alb-controller/) 전용 SG와 중앙 워커의 ALB 대상 SG는 데이터 서비스 승인 목록에 포함하지 않는다.

| 역할 | `rds` TCP 5432 | `redis` TCP 6379 | `kafka` TCP 9092 |
| --- | --- | --- | --- |
| `central` | 명시 승인 시 | 명시 승인 시 | 명시 승인 시 |
| `seoul` | 명시 승인 시 | 명시 승인 시 | 명시 승인 시 |
| `daejeon` | 명시 승인 시 | 명시 승인 시 | 명시 승인 시 |
| `ai` | 설정 불가 | 설정 불가 | 설정 불가 |
| `platform` | 설정 불가 | 설정 불가 | 설정 불가 |

## 연결과 입력

1. 각 환경에서 `node_data_access`에 `map(set(string))`을 입력한다. EKS를 끈 상태의 역할 지정, 승인 대상 외 역할, 알 수 없거나 비활성인 서비스, null 서비스 목록·원소는 거부한다. 같은 서비스를 반복해도 규칙은 한 개다. 전체 입력을 생략하거나 null로 주면 기본값을 사용한다.
2. [EKS 시작 템플릿](../eks/node-groups.tf)은 클러스터 공용 SG를 모든 워커에 유지한다. 선택된 역할마다 같은 VPC에 수신·송신 규칙이 없는 `aws_security_group.node_data[역할]`을 하나 만들고 해당 역할 워커에만 붙인다. 이 SG는 출발지를 식별한다. 워커 송신에는 기존 연결 SG의 허용 규칙이 필요하다.
3. 이 모듈은 공급자·리소스 없이 `eks_enabled`, 요청 맵, `node_security_group_ids`와 `service_clients`를 검증한다. `service_clients`의 서비스 값은 비활성이면 `null`, 활성이면 기존 수동 SG 맵이다. 역할과 ID는 일대일이어야 한다. **`eks-node-central`, `eks-node-seoul`, `eks-node-daejeon`은 역할을 제거한 뒤에도 세 서비스 모두 수동 입력에서 예약한다.** 수동 맵 안의 중복 ID와 현재 노드 SG ID의 수동 재사용도 거부한다.
4. 출력 `client_security_group_ids`의 서비스별 맵을 [RDS](../rds/security.tf), [Redis](../redis/security.tf), [Kafka](../kafka/security.tf)의 기존 `aws_vpc_security_group_ingress_rule.client`가 받는다. `eks-node-<역할>`을 규칙 키로 사용하고 SG ID는 값으로만 넘긴다. ID가 미정이어도 주소를 정할 수 있다. 클러스터 공용 SG를 수동 입력하거나 수신 출발지로 쓰는 것은 기존 환경 검증과 각 규칙의 사전 조건에서 막는다. 데이터 포트에 CIDR이나 별도 송신 허용을 추가하지 않는다.

아래는 EKS와 세 서비스를 모두 활성화한 [sandbox 모의 시험](../../environments/sandbox/tests/node-access.tftest.hcl)의 입력이다. sandbox에서는 로컬 모의 검증만 진행한다. demo의 실제 허용 목록은 별도 승인한다.

```hcl
node_data_access = {
  central = ["rds"]
  seoul   = ["redis"]
  daejeon = ["kafka"]
}
```

## 배치와 보안 한계

[백엔드 PR #14의 디렉터리 설계](https://github.com/MoDuTa/backend/blob/ace8f10ec92be80dfac2efad1904646627828c4f/docs/백엔드_디렉터리_설계.md#L89-L108)에 따라 접근 검토 단위를 구분한다.

- 중앙 12종은 `gateway`, `account`, `tenant`, `policy`, `notification`, `billing`, `payment`, `settlement`, `mileage`, `statistics`, `simulator`, `rental-central`이다.
- 지역 7종은 `rental-regional`, `station`, `bike`, `integration`, `field-ops`, `report`, `prediction`이다. 서울과 대전은 같은 코드를 지자체별 설정으로 분리한다. 지역 `prediction`은 AI API를 호출하며 AI 그룹의 추론 서버는 이 정책에서 데이터 접근을 받지 않는다.
- Gateway의 `central/gateway:8080` 연결과 별도로 서비스별 데이터 접근표, 개별 업무 서비스 네임스페이스·포트, 지자체 번호, Vault 주입 방식, Pod 자원 요청량과 운영 환경 변수는 미확정이다. 배치 후보만으로 접근을 승인하지 않는다.

같은 워커의 Pod는 노드 SG 권한을 공유할 수 있다. [연결된 모든 SG의 허용 규칙이 합쳐지므로](https://docs.aws.amazon.com/vpc/latest/userguide/security-group-rules.html) 공용·수동 SG 경로와 실제 Pod 송신 ENI를 함께 확인한다. 수동 SG 소유자, 다른 ENI 연결, 외부에서 추가한 허용 규칙은 이 모듈이 판별하지 못한다. 노드 배치와 Kubernetes NetworkPolicy의 실제 집행, 애플리케이션 인증과 지자체 소속 검증이 필요하다. TLS와 함께 [PostgreSQL 계정·스키마](../rds/README.md#계정-발급과-권한-시험-기준), [Redis 키·명령 ACL](../redis/README.md#용도별-접근-권한), [Kafka SASL·토픽과 소비 그룹 ACL](../kafka/README.md#단일-브로커-운영-제안)로 권한을 제한한다.

## 적용 전 노드 SG 참조 검사

`central = []`는 전용 SG를 연결한 채 접근만 회수한다. 역할 키를 제거하면 해당 SG가 삭제 대상이 되고 변경 후 입력에는 이전 ID가 없다. 직전 출력의 자동 키를 수동으로 복사하면 입력 검증이 거부한다. 수동 키를 `billing`으로 바꾸거나 다른 서비스에 이전 ID를 넣은 경우는 [저장 계획 검사기](../../../scripts/check_node_access_changes.py)로 확인한다.

AWS 사용 승인 후 배포 담당자는 **적용 전에 demo의 전체 저장 계획**을 검사한다. 저장소 루트에서 `PLAN`에 저장 계획의 절대 경로를 지정한다. 부분 계획이나 필터링한 JSON을 사용하지 않는다.

```bash
set -eo pipefail
terraform -chdir=terraform/environments/demo show -json "$PLAN" |
  python3 -B scripts/check_node_access_changes.py
```

검사기는 `module.eks[0].aws_security_group.node_data`의 삭제와 두 순서의 교체에서 기존 `before.id`를 수집한다. RDS·Redis·Kafka의 모든 `aws_vpc_security_group_ingress_rule.client`에 대해 변경 전·후 `referenced_security_group_id`를 대조한다. **계획 시작 시 참조가 있으면 같은 계획에서 규칙을 삭제·교체하거나 다른 SG로 바꿔도 노드 SG를 삭제·교체할 수 없다.** 변경 후 새로 생기는 참조와 유지되는 참조도 차단한다.

| 종료 코드 | 판정과 대응 |
| --- | --- |
| 0 | 계획 내 참조 대조 통과. 서비스별 검사와 검토까지 마친 동일 저장 계획만 승인·적용한다. |
| 1 | 변경 전 또는 후에 삭제·교체 대상 SG를 참조한다. 새 참조를 제거하고 기존 접근은 [별도 계획으로 먼저 회수](#승인-후-추가회수와-복구)한다. |
| 2 | 입력 오류 또는 검증 불가. 전체 계획의 누락·불일치를 확인하고 다시 검사한다. 삭제·교체 후보가 있을 때 변경 후 출발지 SG가 미정이면 중단한다. 삭제 후보가 없는 최초 생성에서는 새 SG ID가 미정이어도 된다. |

**파이프라인 실패 또는 0 이외의 종료 코드면 적용을 중단한다.** Kafka 최종 폐기 예외는 이 검사에 적용하지 않는다. [합성 회귀 검사](../../../scripts/test_node_access_changes.py)는 실제 계획 검사를 대체하지 않는다. 계획과 JSON에는 민감한 값이 포함될 수 있으므로 Git과 로그에 남기지 않는다.

## 승인 후 추가·회수와 복구

[demo 모의 시험](../../environments/demo/tests/node-access.tftest.hcl)은 같은 모의 상태에서 접근 추가·회수와 SG 분리를 검증한다. 검사기 코드 0만으로는 실제 연결 차단이나 계획 밖의 수동 규칙을 확인할 수 없다. AWS 사용 승인 후 단계별로 전체 저장 계획과 비용을 검토하고 실제 연결을 시험한다.

Kafka는 브로커 활성화 전과 SG 변경 직후마다 [전체 수신 규칙 대조](../kafka/README.md#전체-수신-규칙-대조)를 수행한다. 독립 승인표에는 수동 서비스 키와 승인된 `eks-node-<역할>` 키를 함께 기록한다. 회수한 역할의 규칙이 남아 있거나 승인된 수동 SG가 누락되면 다음 단계로 진행하지 않는다.

1. **준비** — 담당 서비스와 목적지·포트·기간을 승인하고 기존 SG, ENI, 시작 템플릿 버전과 워커를 기록한다. 예를 들어 `central = []`로 전용 SG만 먼저 연결한다. 역할 키 추가·제거 시 [시작 템플릿 버전 변경으로 해당 그룹의 워커가 교체될 수 있다](https://docs.aws.amazon.com/eks/latest/userguide/launch-templates.html). 여유 IP·용량, PodDisruptionBudget과 단일 워커 중단 영향을 확인한다. 클러스터·노드 그룹 자체나 데이터 자원의 삭제·교체가 계획되면 중단한다.
2. **허용** — 노드 등록, 제어 영역 통신, DNS·프로브, 실제 ENI의 공용·전용 SG를 확인한다. 승인된 목적지만 목록에 넣는다. 역할 키가 같으면 대상 서비스 변경은 수신 규칙만 바꾼다. 허용·비허용 그룹에서 각 포트의 신규 연결과 서비스 인증 성공·거부를 대조한다.
3. **접근 회수** — 대상 서비스만 목록에서 뺀다. 예를 들어 `central = ["rds", "redis", "kafka"]`를 모두 회수할 때는 `central = []`로 역할 키와 전용 SG를 유지한다. 워커 교체 없이 해당 수신 규칙만 제거하는 전체 계획을 검사·승인·적용한다.
4. **실제 차단 확인** — 각 서비스의 실제 수신 규칙에서 해당 SG 참조가 사라졌는지 확인한다. 승인된 수동 규칙과 다른 역할·서비스의 접근이 유지되는지, 실제 송신 ENI의 다른 SG나 계획 밖의 수동 규칙으로 우회할 수 있는지 대조한다. [기존 연결은 지속될 수 있으므로](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/security-group-connection-tracking.html) 연결 풀을 정리한 뒤 회수한 노드에서 각 대상 포트의 신규 연결 거부를 시험한다. 불일치하거나 확인할 수 없으면 다음 단계로 진행하지 않는다.
5. **SG 제거·교체** — 차단 확인 후에만 역할 키를 제거하거나 SG 교체를 준비한다. 마지막 역할을 제거하면 `node_data_access = {}`가 된다. **새 전체 저장 계획**을 생성하고 [노드 SG 참조 검사](#적용-전-노드-sg-참조-검사)를 다시 실행한다. 시작 템플릿 변경에 따른 워커 교체 영향을 검토하고 승인 후 적용한다. 실제 워커 ENI에서 기존 SG가 분리됐는지 확인하고 삭제가 지연되면 잔여 참조를 조사한다.
6. **복구** — 오허용 시 대상 규칙을 우선 회수한다. 워커 등록이나 서비스 연결에 실패하면 변경을 멈추고 마지막으로 승인된 역할·서비스 입력을 복원해 다시 검토한다. 공용 SG나 전체 CIDR을 열지 않는다. 시작 템플릿 버전, 노드 Ready, DNS, 수동 SG와 거부 경로를 재검증한다. 접근 회수를 위해 데이터 서비스 입력을 `null`로 바꾸지 않는다. [Kafka 루트와 로그](../kafka/README.md#배포-전-루트-볼륨-검사) 등 데이터 보존 검사를 별도로 수행한다.
