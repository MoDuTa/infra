# EKS 노드 그룹별 데이터 접근

[환경 입력](../../README.md#노드-그룹별-데이터-접근) · [EKS 워커](../eks/README.md#워커와-워크로드-배치) · [정책 테스트](tests/grants.tftest.hcl) · [승인 후 점검](../../../docs/infra-implementation-checklist.md#노드-그룹별-데이터-접근)

**sandbox와 demo 모두 `node_data_access = {}`가 기본값이다.** 노드용 SG와 추가 수신 규칙은 0개다. 서비스별 운영 접근 목록은 협의 중이다. 기존에 별도 승인한 수동 SG는 유지한다.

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
3. 이 모듈은 공급자·리소스 없이 `eks_enabled`, 요청 맵, `node_security_group_ids`와 `service_clients`를 검증한다. `service_clients`의 서비스 값은 비활성이면 `null`, 활성이면 기존 수동 SG 맵이다. 역할과 ID는 일대일이어야 한다. 수동 맵 안의 중복 ID, 신청한 역할의 자동 키 또는 전용 ID를 다른 서비스에 재사용하는 입력도 거부한다.
4. 출력 `client_security_group_ids`의 서비스별 맵을 [RDS](../rds/security.tf), [Redis](../redis/security.tf), [Kafka](../kafka/security.tf)의 기존 `aws_vpc_security_group_ingress_rule.client`가 받는다. `eks-node-<역할>`을 규칙 키로 사용하고 SG ID는 값으로만 넘긴다. ID가 미정이어도 주소를 정할 수 있다. 클러스터 공용 SG를 수동 입력하거나 수신 출발지로 쓰는 것은 기존 환경 검증과 각 규칙의 사전 조건에서 막는다. 데이터 포트에 CIDR이나 별도 송신 허용을 추가하지 않는다.

아래는 EKS와 세 서비스를 모두 활성화한 [sandbox 모의 시험](../../environments/sandbox/tests/node-access.tftest.hcl)의 입력이다. 실제 환경별 허용 목록은 별도 승인한다.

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
- 서비스별 접근표, 네임스페이스, 8080 사용 여부, 지자체 번호, Vault 주입 방식, Pod 자원 요청량과 운영 환경 변수는 미확정이다. 배치 후보만으로 접근을 승인하지 않는다.

같은 워커의 Pod는 노드 SG 권한을 공유할 수 있다. [연결된 모든 SG의 허용 규칙이 합쳐지므로](https://docs.aws.amazon.com/vpc/latest/userguide/security-group-rules.html) 공용·수동 SG 경로와 실제 Pod 송신 ENI를 함께 확인한다. 수동 SG 소유자, 다른 ENI 연결, 외부에서 추가한 허용 규칙은 이 모듈이 판별하지 못한다. 노드 배치와 Kubernetes NetworkPolicy의 실제 집행, 애플리케이션 인증과 지자체 소속 검증이 필요하다. TLS와 함께 [PostgreSQL 계정·스키마](../rds/README.md#계정-발급과-권한-시험-기준), [Redis 키·명령 ACL](../redis/README.md#용도별-접근-권한), [Kafka SASL·토픽과 소비 그룹 ACL](../kafka/README.md#단일-브로커-운영-제안)로 권한을 제한한다.

## 승인 후 추가·회수와 복구

[demo 모의 시험](../../environments/demo/tests/node-access.tftest.hcl)은 같은 모의 상태에서 다음 단계를 검증한다. 실제 변경은 승인 후 단계별로 전체 저장 계획과 비용을 검토한다.

Kafka는 브로커 활성화 전과 SG 변경 직후마다 [전체 수신 규칙 대조](../kafka/README.md#전체-수신-규칙-대조)를 수행한다. 독립 승인표에는 수동 서비스 키와 승인된 `eks-node-<역할>` 키를 함께 기록한다. 회수한 역할의 규칙이 남아 있거나 승인된 수동 SG가 누락되면 다음 단계로 진행하지 않는다.

1. **준비** — 담당 서비스와 목적지·포트·기간을 승인하고 기존 SG, ENI, 시작 템플릿 버전과 워커를 기록한다. 예를 들어 `central = []`로 전용 SG만 먼저 연결한다. 역할 키 추가·제거 시 [시작 템플릿 버전 변경으로 해당 그룹의 워커가 교체될 수 있다](https://docs.aws.amazon.com/eks/latest/userguide/launch-templates.html). 여유 IP·용량, PodDisruptionBudget과 단일 워커 중단 영향을 확인한다. 클러스터·노드 그룹 자체나 데이터 자원의 삭제·교체가 계획되면 중단한다.
2. **허용** — 노드 등록, 제어 영역 통신, DNS·프로브, 실제 ENI의 공용·전용 SG를 확인한다. 승인된 목적지만 목록에 넣는다. 역할 키가 같으면 대상 서비스 변경은 수신 규칙만 바꾼다. 허용·비허용 그룹에서 각 포트의 신규 연결과 서비스 인증 성공·거부를 대조한다.
3. **회수** — 먼저 대상 서비스를 목록에서 뺀다. 모두 회수할 때는 역할 키와 빈 집합을 유지한다. 수동 SG가 그대로인지, 우회 경로가 없는지 확인한다. [기존 연결은 지속될 수 있으므로](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/security-group-connection-tracking.html) 연결 풀을 정리하고 신규 연결 거부까지 시험한다. 다음 변경에서 역할 키를 제거한다. 기존 워커·ENI의 SG 분리와 참조 규칙 제거를 확인하고 SG 삭제가 지연되면 잔여 참조를 조사한다.
4. **복구** — 오허용 시 대상 규칙을 우선 회수한다. 워커 등록이나 서비스 연결에 실패하면 변경을 멈추고 마지막으로 승인된 역할·서비스 입력을 복원해 다시 검토한다. 공용 SG나 전체 CIDR을 열지 않는다. 시작 템플릿 버전, 노드 Ready, DNS, 수동 SG와 거부 경로를 재검증한다. 접근 회수를 위해 데이터 서비스 입력을 `null`로 바꾸지 않는다. [Kafka 루트와 로그](../kafka/README.md#배포-전-루트-볼륨-검사) 등 데이터 보존 검사를 별도로 수행한다.
