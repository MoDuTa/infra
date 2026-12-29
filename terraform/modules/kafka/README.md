# Kafka 전용 EC2

[환경별 활성화](../../README.md#kafka-활성화) · [검증 체크리스트](../../../docs/infra-implementation-checklist.md#kafka-구축과-시험-종료-전) · [시험 예산](../../../README.md#비용-관리)

중앙·서울·대전 서비스가 대여·반납, 대여소 재고와 마일리지 이벤트를 한 브로커로 전달한다. EKS 워커 교체와 Cluster Autoscaler 축소가 브로커 수명에 영향을 주지 않도록 EKS 밖에 EC2 한 대를 둔다. 지자체별 인스턴스나 관리형 MSK는 v0.45의 72시간 시험 범위에 추가하지 않는다. 설치, 패치, 장애 대응과 로그 복구는 팀이 담당한다.

| 상태 | 범위 |
| --- | --- |
| Terraform 구현 | 승인 AMI 검사, 전용 사설 EC2 한 대, 암호화 루트 볼륨, 전용 SG와 선택적 클라이언트 규칙, 출력과 모의 테스트 |
| 운영 제안 | Kafka·Java 버전, 단일 KRaft 구성, 서비스 실행 방식, 인증·인가 및 보존 정책 |
| 승인 후 검증 | 실제 AMI·인스턴스 가용성, 설치·기동·통신, 장애 복구와 이벤트 재처리, 부하와 비용 |

## 입력과 출력

두 환경에서 `kafka`의 기본값은 `null`이다. 이때 모듈 인스턴스는 0개이며 AMI 조회와 관련 자원 생성이 없고 환경 출력도 `null`이다. 활성화는 EKS·IAM·RDS·Redis·ECR·모델 S3와 독립적이다.

| 구분 | sandbox · 로컬 모의 검증 전용 | demo · 사용 승인 후 구축 |
| --- | --- | --- |
| 리전 | 시드니 `ap-southeast-2` | 서울 `ap-northeast-2` |
| EC2 | 1대 모의 구성, 유형 필수 | `t3.medium` 1대 |
| gp3 합계 | 모의 입력 필수, AMI 루트 이상 30GiB 이하 | 30GiB 고정 |
| 환경의 NAT / EIP / S3 게이트웨이 엔드포인트 | 0 / 0 / 0 | 2 / 2 / 1 |

| 입력 | 제약 |
| --- | --- |
| `environment`, `vpc_id`, `subnet_id` | 환경 루트가 환경명, 기존 VPC와 `module.network.workload_subnet_ids[0]`을 전달한다. 계정 제한과 리전, 공통 태그는 환경 공급자를 따른다. |
| `ami_id` | 리전별 승인 ID 필수. 이름 검색이나 최신 버전 자동 선택을 사용하지 않는다. |
| `instance_type` | demo는 신청 사양 고정. sandbox 모의 입력은 `t3.small`·`t3.medium`만 허용한다. |
| `volume_size` | 전체 EBS 용량을 GiB 정수로 입력한다. sandbox 모의 입력의 상한은 30GiB다. |
| `client_port` | 현재 TCP 9092만 허용한다. 포트 지정으로 TLS나 인증이 활성화되지는 않는다. |
| `client_security_group_ids` | 수동 서비스 키 및 승인된 `eks-node-<역할>` 키와 중복 없는 SG ID의 맵. 기본 `{}`로 수신 규칙이 없다. |
| `eks_cluster_security_group_id` | 환경에서 활성 EKS의 공용 SG를 전달한다. 비활성 시 `null`이다. |
| `kafka.associate_public_ip_address` | 환경 입력에서 `true`를 거부한다. EC2의 공인 IPv4는 항상 비활성이다. |

환경 출력 `kafka`에는 `instance_id`, `instance_type`, `private_ip`, `private_dns`, `availability_zone`, `subnet_id`, `security_group_id`, `client_security_group_ids`, `client_port`, `volume_id`, `volume_size`가 있다. 사설 DNS와 포트는 접속 후보이며 브로커 실행이나 인증 성공을 뜻하지 않는다. 교체 후 클라이언트가 받은 브로커 주소, 인증서 SAN, DNS 해석 및 `advertised.listeners`를 다시 대조한다.

## 네트워크와 AMI 승인

- 기존 데이터 서브넷은 RDS·Redis용으로 인터넷 기본 경로가 없다. 서버 패치와 관리 경로를 별도로 승인할 수 있도록 Kafka는 첫 워크로드 사설 서브넷에 둔다. AZ 순서를 바꾸면 서브넷과 EC2가 교체될 수 있다. 다른 AZ의 클라이언트도 VPC 내부 경로를 이용하며 AZ 간 전송 비용을 확인한다.
- [전용 SG](security.tf)에 승인된 클라이언트 SG별로 TCP 9092 수신 규칙을 선언한다. 목록 밖에서 추가한 규칙은 [전체 수신 규칙 대조](#전체-수신-규칙-대조)로 확인한다. CIDR, SSH, 컨트롤러 포트, 추가 EIP, 키 페어와 인스턴스 프로파일을 구성하지 않는다. IMDSv2 토큰을 요구하고 응답 홉 제한은 1이다. 공용 EKS SG는 환경 입력과 수신 규칙 생성 전 조건에서 ID로 차단한다.
- [EKS 워커](../eks/node-groups.tf)는 기본적으로 클러스터 공용 SG만 사용한다. [노드 그룹별 접근](../node-access/)에서 `kafka`를 명시한 역할의 전용 SG와 수동으로 승인한 서비스 SG만 수신 목록에 넣는다. 실제 송신 ENI·TCP 9092 송신, TLS·클라이언트 인증과 토픽별 ACL을 확인한다. 접근 회수 시 Kafka 입력과 기존 루트 볼륨을 유지한다.
- 승인 후 [aws_ami](https://github.com/hashicorp/terraform-provider-aws/blob/v6.25.0/website/docs/d/ami.html.markdown)가 해당 리전에서 지정한 ID만 조회한다. 사용 가능 상태, x86_64, HVM, ENA와 제품 코드 부재를 검사한다. [EC2의 `platform`](https://docs.aws.amazon.com/AWSEC2/latest/APIReference/API_Image.html)은 Linux에서 비어 있으므로 과금 분류인 `platform_details`가 `Linux/UNIX`인 이미지만 허용한다. 소유자 자동 검증은 없다. AMI 승인 시 리전·ID와 `owner_id`를 신뢰하는 배포처의 기록과 대조하고 OS·패치, EBS 암호화 키 사용 권한, 할당량과 AZ별 인스턴스 지원을 확인한다.
- [블록 장치 매핑](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/instance-block-device-mapping.html)은 `root_device_name`과 장치명이 정확히 일치하는 EBS 루트 하나만 허용한다. 이름이 비었거나 루트 크기를 확인할 수 없거나 승인한 전체 용량을 초과하면 중단한다.
- 사전 구성 AMI를 우선 검토한다. Kafka·JDK 바이너리만 포함하고 기존 클러스터 메타데이터, 인증서 개인키나 비밀번호를 복제하지 않는다. 패키지 설치 시에도 검증된 배포처, 서명과 체크섬을 대조하고 승인된 사설 전달 경로를 사용한다. 자동 다운로드나 설치 User Data는 없다.

### 전체 수신 규칙 대조

**브로커 활성화 전과 SG 변경 직후마다** 배포 담당자가 새로 조회한다. demo의 `kafka` 출력이 `null`이면 비활성으로 기록하고 검사를 통과한 것으로 표시하지 않는다. 활성 구성에서는 `kafka.security_group_id`와 승인된 조회 대상이 일치해야 한다. [모듈 출력](outputs.tf)의 `client_security_group_ids`는 개별 `aws_vpc_security_group_ingress_rule`로 관리하는 규칙만 보여 준다. 계획에 변경이 없어도 미승인 규칙이 남을 수 있다. 같은 SG에 인라인 `ingress = []`를 섞지 않는다.

1. **승인표를 먼저 확정한다.** 계정·리전·전용 SG ID 및 서비스별 소스 SG를 독립적으로 승인받는다. `APPROVAL`은 저장소 밖에 보관한 승인 JSON 파일의 경로다. 실제 조회 결과나 관리 중인 규칙 출력에서 허용 목록을 만들지 않는다. 아래는 가상의 demo 예시다.

```json
{
  "account_id": "123456789012",
  "region": "ap-northeast-2",
  "security_group_id": "sg-0123456789abcdef0",
  "client_security_group_ids": {"rental": "sg-0123456789abcdef1"}
}
```

2. **AWS 사용 승인 후에만** 읽기 전용 주체의 계정과 대상 환경을 확인한다. 저장소 루트에서 `REGION`과 `TARGET_SG`를 승인표와 대조한 후 다음 Bash 예시를 실행한다. 최신 AWS CLI의 [DescribeSecurityGroups](https://docs.aws.amazon.com/cli/latest/reference/ec2/describe-security-groups.html)로 빈 SG도 식별하고 [DescribeSecurityGroupRules](https://docs.aws.amazon.com/cli/latest/reference/ec2/describe-security-group-rules.html)는 대상 ID만 필터링한다. CLI 자동 페이지 순회로 첫 페이지부터 마지막까지 수집한다. `--no-paginate`, `--max-items`, `--starting-token`이나 응답을 자르는 `--query`를 쓰지 않는다.

```bash
(
  set -euo pipefail
  umask 077
  capture="$(mktemp -d)"
  trap 'rm -f "$capture/group.json" "$capture/rules.json"; rmdir "$capture"' EXIT
  aws ec2 describe-security-groups --region "$REGION" --group-ids "$TARGET_SG" \
    --output json --no-cli-pager > "$capture/group.json"
  aws ec2 describe-security-group-rules --region "$REGION" \
    --filters "Name=group-id,Values=$TARGET_SG" \
    --output json --no-cli-pager > "$capture/rules.json"
  python3 -B scripts/check_kafka_ingress.py --approval "$APPROVAL" \
    --group "$capture/group.json" < "$capture/rules.json"
)
```

3. **일치할 때만 진행한다.** [오프라인 검사기](../../../scripts/check_kafka_ingress.py)는 소유 계정·리전·대상 ID를 SG와 규칙의 ARN 및 소유자 정보로 확인한다. 두 조회의 전체 수신을 각각 독립 승인표와 대조한다. 같은 계정의 승인된 소스 SG마다 TCP 9092 단일 포트 규칙이 정확히 하나씩 있어야 한다. 송신은 전체 수집 여부를 확인할 때만 건수를 대조한다. 빈 승인표(`client_security_group_ids = {}`)는 실제 수신도 0개일 때만 일치한다. `10.42.0.0/16`의 TCP 9092 한 건만 남아도 중단한다.
4. **실패 시 중단한다.** 검사기 종료 코드 0은 일치, 1은 정책 위반, 2는 대상·입력 또는 조회 완전성 확인 불가다. 조회 실패, 일부 페이지, 남은 `NextToken`, ARN 누락이나 두 조회 사이의 변경을 빈 결과로 대체하지 않는다. 파일만으로 수집 경위와 최신성을 증명할 수 없으므로 원본을 편집하거나 이전 결과를 재사용하지 않는다. 자동 삭제·수정 없이 원인을 확인하고 두 조회부터 다시 수행한다. [로컬 회귀 검사](../../../scripts/test_kafka_ingress.py)는 합성 JSON만 사용한다.

### 송신과 DNS 정책

sandbox와 demo 모두 [Kafka 전용 SG](security.tf)에 일반 신규 송신 허용 규칙이 없다(`egress = []`). [SG는 상태 기반](https://docs.aws.amazon.com/vpc/latest/userguide/vpc-security-groups.html)이므로 허용된 TCP 9092 연결의 응답은 나갈 수 있다. sandbox에는 NAT와 S3 엔드포인트가 없다. demo의 첫 워크로드 서브넷은 [같은 AZ의 NAT와 공유 S3 게이트웨이 엔드포인트](../network/README.md)에 연결된다. 경로가 있어도 전용 SG는 S3 요청, 패키지 다운로드, SSM 및 외부 지표 전송을 위한 신규 연결을 허용하지 않는다.

두 환경 모두 [VPC DNS](../network/main.tf)를 사용한다. **[SG 규칙으로는 Route 53 Resolver(AmazonProvidedDNS)와 주고받는 DNS 질의를 차단할 수 없다](https://docs.aws.amazon.com/vpc/latest/userguide/security-group-rules.html).** [VPC 내부 리졸버](https://docs.aws.amazon.com/vpc/latest/userguide/AmazonDNS-concepts.html)를 통해 공인 IP나 NAT 없이도 외부 도메인을 조회할 수 있다. 이름이 해석돼도 해당 서비스에 연결하려면 별도 경로와 통신 허용이 필요하다. 반면 질의 이름 자체에 정보가 담겨 외부로 유출될 위험은 남는다.

- AWS 사용 승인 후 Kafka 활성화 전에 배포 담당자가 각 VPC의 DNS 정책을 확인한다. 승인된 사설 DNS와 내부 서비스 이름, 브로커의 `advertised.listeners` 주소가 올바르게 해석되는지 시험하고 외부 도메인 질의와 실제 연결 허용 범위를 각각 대조한다. 설치·관리·인증서 주입·모니터링 경로를 검증할 때까지 활성화를 보류한다.
- 필요하면 [Route 53 Resolver DNS Firewall](https://docs.aws.amazon.com/Route53/latest/DeveloperGuide/resolver-dns-firewall.html)과 DNS 질의 로그·이상 질의 모니터링을 검토한다. 같은 VPC의 기존 서비스에 미치는 영향과 추가 비용을 확인하고 별도 승인을 받는다. Kafka 모듈은 이 기능이나 별도 NAT·엔드포인트·관리 호스트를 생성하지 않는다.

## 단일 브로커 운영 제안

[Apache Kafka 4.3.2](https://kafka.apache.org/43/getting-started/quickstart/)와 보안 패치를 적용한 [JDK 21](https://kafka.apache.org/43/operations/java-version/)을 시험 후보로 둔다. 사용 시점에 지원 버전, 백엔드 클라이언트 호환성과 취약점 조치 상태를 재확인한다. [KRaft 결합 모드](https://kafka.apache.org/43/operations/kraft/)로 ZooKeeper 없이 브로커와 컨트롤러를 같은 프로세스에서 실행한다. **한 대가 중단되면 전체 발행·소비가 멈춘다.** 운영용 고가용성에는 별도 장애 영역의 다중 브로커, 홀수 컨트롤러 정족수와 복제 예산을 다시 설계해야 한다.

아래는 [리스너](https://kafka.apache.org/43/security/listener-configuration/)와 [브로커 설정](https://kafka.apache.org/43/configuration/broker-configs/)의 검토안이다. 설치 파일에 그대로 적용할 완성 설정은 아니다.

| 항목 | 단일 노드 시험 기준 |
| --- | --- |
| 역할·식별자 | `process.roles=broker,controller`, `node.id=1` 제안. 동적 정족수에서 `controller.quorum.bootstrap.servers=127.0.0.1:9093`을 사용하고 정적 `controller.quorum.voters`는 생략한다. |
| 클라이언트 | `CLIENT`는 사설 IP의 9092에 바인딩하고 `SASL_SSL`과 SCRAM-SHA-512를 제안한다. 평문 리스너를 두지 않는다. |
| 내부 통신 | `controller.listener.names=CONTROLLER`는 `127.0.0.1:9093`, `inter.broker.listener.name=BROKER`는 `127.0.0.1:9094`를 제안한다. 둘 다 루프백에만 바인딩하고 SSL과 상호 인증을 검토한다. SG에 개방하지 않는다. |
| 주소와 TLS | `listener.security.protocol.map`에 각 프로토콜을 명시한다. `advertised.listeners`에는 CLIENT의 클라이언트가 해석할 사설 DNS와 BROKER의 로컬 주소만 둔다. CONTROLLER는 제외한다. 각 주소에 맞는 DNS·IP SAN과 신뢰 체인을 검증한다. |
| 로그와 메타데이터 | 같은 루트에 `log.dirs=/var/lib/kafka/data`, `metadata.log.dir=/var/lib/kafka/metadata`를 제안한다. 임시 경로나 매 기동 시 비우는 디렉터리를 피한다. |
| 업무 토픽 | `default.replication.factor=1`, `min.insync.replicas=1`. 토픽별 복제 계수도 1로 맞춘다. `acks=all`도 사본은 하나다. |
| 내부 토픽 | `offsets.topic.replication.factor=1`, `transaction.state.log.replication.factor=1`, `transaction.state.log.min.isr=1`을 검토한다. Share Group을 채택할 때는 `share.coordinator.state.topic.replication.factor`와 `share.coordinator.state.topic.min.isr`도 1로 맞춘다. |

1. 최초 생성이 승인된 새 볼륨임을 확인하고 데이터·메타데이터 디렉터리가 모두 비어 있을 때만 새 Cluster ID를 한 번 생성해 기록하고 `kafka-storage.sh format --standalone`으로 초기화한다. 기존 볼륨에서 `meta.properties`가 없거나 저장소 이력이 불분명하면 빈 디렉터리여도 중단한다. **재기동·복구 과정에서 자동 포맷이나 로그 초기화를 하지 않는다.**
2. [SASL](https://kafka.apache.org/43/security/authentication-using-sasl/)과 [StandardAuthorizer](https://kafka.apache.org/43/security/authorization-and-acls/)를 구성한다. 노드·초기 관리 주체와 애플리케이션 사용자를 분리한다. 기본 거부 후 [담당 토픽과 그룹별 ACL](#토픽과-컨슈머-그룹별-acl)을 적용한다. 인증서·개인키·비밀번호는 승인한 외부 주입·회전 경로로 전달한다. Terraform 입력·상태·출력, AMI, 로그에 넣지 않는다.
3. 전용 비특권 사용자와 systemd 서비스를 준비한다. 저장 경로·권한·볼륨 ID와 `meta.properties`의 Cluster ID, Node ID, 디렉터리별 ID를 대조한다. 오류 시 기동을 중단하고 자동 초기화를 금지한다. 정상 종료 시간을 확보하고 장애 재시작 횟수를 제한한다. 시작 후 정족수 리더, 내부 토픽, TLS·인증 오류와 허용·차단 ACL을 시험한다.
4. [T3](https://aws.amazon.com/ec2/instance-types/t3/)의 2 vCPU와 메모리(small 2GiB, medium 4GiB)를 기준으로 OS·페이지 캐시·JVM 네이티브 메모리 여유를 둔다. demo 힙 1GiB는 초기 시험 제안이다. 모의 시험으로 실제 메모리 사용량을 확인할 수 없다. GC·RSS·OOM, CPU 크레딧, 디스크 지연과 소비 지연을 측정해 systemd 자원 한도와 힙을 조정한다. [Standard 모드](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/burstable-performance-instances-standard-mode.html)로 잉여 크레딧 과금을 피하되 소진 시 처리량 저하를 시험한다.
5. 토픽 수, 파티션 수와 [보존 정책](https://kafka.apache.org/43/configuration/topic-configs/)은 발생량과 재처리 목표에 맞춰 협의한다. `retention.bytes`는 파티션별이며 삭제는 세그먼트 단위다. 설치 후 루트 파일시스템의 실제 가용량을 측정한다. OS와 서비스 로그의 추가 사용량, 메타데이터·내부 토픽, 활성 세그먼트와 삭제 지연에 필요한 여유를 뺀 범위에서 파티션별 보존량 합계를 정한다. 실측 전에는 30GiB 전체를 로그 예산으로 잡지 않는다. 디스크 사용률·inode 여유·증가 속도와 가장 오래된 미처리 이벤트의 나이를 감시하고, 복구 예상 시간보다 먼저 용량이 소진될 전망이면 유입을 중단한다. 최장 183시간의 공백 뒤에는 브로커를 다시 켜도 시간 기준 보존 기간이 지난 로그가 삭제될 수 있다. 중지 전 미처리 범위를 확인하고 재기동 후 파티션별 첫 오프셋과 소비 위치를 대조한다.

### 서비스 기동과 토픽 생성

[백엔드 공통 규격 4.3의 6·7항](https://github.com/MoDuTa/backend/blob/21e100da214ecac21b3916f029e4d734cf437027/docs/공통_API·DB규격.md#L122-L123)과 [디렉터리 설계 4.12](https://github.com/MoDuTa/backend/blob/21e100da214ecac21b3916f029e4d734cf437027/docs/백엔드_디렉터리_설계.md#L488-L513)를 기준으로 한다. 아래는 AWS 사용 승인 후 [서비스 기동과 실패 처리 시험](../../../docs/infra-implementation-checklist.md#kafka-토픽과-실패-처리-시험)에서 확인할 운영안이다.

1. **담당 토픽을 선언한다.** 브로커의 `auto.create.topics.enable=false`로 암묵적 생성을 끈다. 서비스 시작 시 Spring Kafka의 `KafkaAdmin`과 `NewTopic` 빈으로 발행 서비스는 자기 업무 토픽만, 수신 서비스는 자기 컨슈머 그룹의 재시도 토픽과 실패 토픽(DLQ)만 명시적으로 만든다. `@RetryableTopic`을 쓸 때는 `autoCreateTopics = "false"`로 지정하고 [설정 빌더](https://docs.spring.io/spring-kafka/api/org/springframework/kafka/retrytopic/RetryTopicConfigurationBuilder.html)를 쓸 때도 `doNotAutoCreateRetryTopics()`로 자동 생성을 끈다.
2. **이름과 파티션을 대조한다.** [이름 규칙](https://github.com/MoDuTa/backend/blob/21e100da214ecac21b3916f029e4d734cf437027/docs/백엔드_디렉터리_설계.md#L603-L610)에 따라 원본 토픽 + 수신 컨슈머 그룹 + `retry-{간격}` 또는 `dlt`로 분리한다. 실제 그룹 ID·구분자·간격 표기는 백엔드와 대조한다. 파티션 3개는 백엔드 제안이다. 원본 파티션 번호로 전달할 수 있도록 재시도·DLQ의 파티션 수를 원본과 일치시킨다. 단일 KRaft 브로커에서 모두 복제 계수 1, `min.insync.replicas=1`과 `acks=all`을 유지한다.
3. **기존 토픽을 보존한다.** 생성 전 파티션 수·복제 계수·보존 설정을 선언과 비교한다. [KafkaAdmin](https://docs.spring.io/spring-kafka/reference/kafka/configuring-topics.html)은 기존 파티션 수가 더 작으면 증설을 시도할 수 있다. 애플리케이션에 `Alter`·`AlterConfigs`를 주지 않고 자동 설정 변경도 끈다. 차이가 있거나 확인할 수 없으면 기동 완료를 보류하고 담당자가 검토한다. 기존 데이터가 있는 토픽을 임의 삭제·재생성하지 않는다.
4. **준비 상태를 확인한다.** 수신자가 먼저 떠도 원본을 대신 만들지 않는다. 각 서비스는 자신이 발행할 토픽을 먼저 준비하고, 구독할 원본이 아직 없으면 대기 후 재조회한다. 여러 Pod가 동시에 생성을 요청해 이미 존재한다는 응답을 받아도 같은 기준으로 다시 대조한다. 담당 토픽의 설정, 모든 파티션의 리더와 필요한 권한을 확인한다. 권한 거부나 대기 시간 초과는 준비 실패로 알린다.

#### 컨슈머 그룹의 소비 시작점

발행자가 먼저 기동하면 [Kafka 4.3의 기본값 `auto.offset.reset=latest`](https://kafka.apache.org/43/configuration/consumer-configs/#consumerconfigs_auto.offset.reset)에서 커밋이 없는 그룹이 이미 발행된 이벤트를 건너뛸 수 있다. **과거 이벤트까지 처리해야 하는 신규 그룹은 수신 서비스에 `auto.offset.reset=earliest`를 명시한다.** 첫 할당 때 토픽·파티션별로 보존된 첫 오프셋과 로그 끝, 그룹의 커밋 유무를 기록한다. 커밋이 없는 신규 그룹의 실제 시작점이 각 파티션의 보존 시작점과 일치하고 필요한 범위가 남아 있어야 준비 완료로 판정한다. 다른 시작점이 필요하면 첫 발행 전에 파티션별 위치를 합의하고 확인할 때까지 발행을 보류한다.

기존 그룹의 유효한 커밋 오프셋은 강제 초기화하지 않고 그대로 이어 읽는다. 커밋이 사라졌거나 보존 범위를 벗어나면 준비를 보류한다. `earliest`로도 만료된 기록은 읽을 수 없다. 백엔드 담당자가 Rental 원본과 적립 원장 등 처리 이력으로 누락 범위를 확인하고 별도 복구한 뒤 보존분을 업무 키로 중복 없이 반영하고 결과와 오프셋을 대조한다.

**선발행 시험**에서는 Rental이 정상 반납 `ride-ended` 한 건을 먼저 발행하고 커밋 이력이 없는 신규 Mileage 그룹을 기동한다. 해당 파티션에서 선발행 건을 읽고 [적립 조건](#대여-종료와-요금-정정-시험)을 충족한 대여의 적립 원장 1건과 잔액 증가 1회를 확인한다. 처리 후 커밋 오프셋이 해당 이벤트 위치를 지났는지 확인한다. 같은 이벤트를 중복 소비하고 그룹을 재기동해도 추가 적립은 0건이고 잔액이 더 늘지 않아야 한다.

### 토픽과 컨슈머 그룹별 ACL

[Kafka 4.3 권한 표](https://kafka.apache.org/43/security/authorization-and-acls/)에 따라 기본 거부를 유지한다. 인증 주체별로 승인한 토픽 이름을 정확히 열거한다. 소비 그룹은 기존 백엔드 서비스의 승인된 접두사 정책을 유지한다. [인프라 배포 계정](../../../docs/tenant-topics.md)은 기본 그룹과 실제 사용하는 재시도 그룹을 이름별로만 등록한다. 재처리 전용 그룹까지 포함하는 접두사 권한은 부여하지 않는다. `CreateTopics`는 클러스터 생성 권한이 없어도 토픽별 `Create`로 심사할 수 있다. 전체 토픽 와일드카드, `Cluster` 전체 `Create`와 애플리케이션의 `Delete`는 허용하지 않는다.

| 인증 주체 | 허용 범위 | 명시할 권한 | 함께 허용되는 권한 |
| --- | --- | --- | --- |
| 발행 서비스 | 자기 업무 토픽 | `Create`, `Write` | `Describe` |
| 수신 서비스 | 구독을 승인한 업무 토픽 | `Read` | `Describe` |
| 수신 서비스 | 자기 업무 그룹과 [재시도 리스너의 파생 그룹](https://docs.spring.io/spring-kafka/reference/retrytopic/retry-config.html) | 그룹별 `Read` | 그룹별 `Describe` |
| 수신 서비스 | 자기 그룹의 재시도 토픽 | `Create`, `Write`, `Read` | `Describe` |
| 수신 서비스 | 자기 그룹의 DLQ | `Create`, `Write` | `Describe` |

- [Kafka의 권한 포함 규칙](https://kafka.apache.org/43/javadoc/org/apache/kafka/common/acl/AclOperation.html)에 따라 같은 자원의 `Allow Read` 또는 `Allow Write`는 `Describe`를 포함한다. `Create`만으로는 포함되지 않는다. 설정 조회용 `DescribeConfigs`는 별도 권한이다. 필요한 경우 승인한 점검 주체가 대상 토픽에 한해 설정을 대조한다.
- 다른 그룹의 재시도·DLQ 접근과 다른 지자체의 지역 토픽 접근은 기본 거부한다. 중앙·지역 간에는 승인한 이벤트 계약의 발행·구독 방향과 토픽만 열고 수신 시 봉투의 소속도 확인한다. 토픽 생성 권한은 해당 이름에 미리 부여한다.
- 멱등 발행은 공식 권한 표의 클러스터 `IdempotentWrite`를 일괄 부여하지 않는다. [4.3.2의 InitProducerId 검사](https://github.com/apache/kafka/blob/4.3.2/core/src/main/scala/kafka/server/KafkaApis.scala#L1603-L1620)는 `transactional.id`가 없으면 토픽 `Write`로도 초기화를 허용한다. 실제 쓰기는 대상별로 검사한다. 트랜잭션 사용 시 지정 `TransactionalId`의 `Write`와 오프셋 처리에 필요한 입력 토픽·그룹 권한을 별도 검증한다. [Spring Kafka의 비차단 재시도](https://docs.spring.io/spring-kafka/reference/retrytopic.html)는 리스너 컨테이너 트랜잭션과 함께 사용할 수 없다.
- 업무 앱에는 DLQ `Read`, DLQ 소비 그룹 권한이나 재처리용 원본 `Write`를 자동 부여하지 않는다. [기본 DLT 소비자](https://docs.spring.io/spring-kafka/reference/retrytopic/dlt-strategies.html)가 원문을 읽거나 기록하지 않도록 `autoStartDltHandler=false`도 별도로 확인한다. 재처리 담당 주체와 대상별 읽기·재발행 권한은 별도 승인한다.

### 수신 재시도와 DLQ 운영

| 수신 결과 | 처리 기준 |
| --- | --- |
| 일시적 오류 | 원본 파티션에서 기다리지 않고 자기 그룹의 재시도 토픽으로 전달한다. 최초 처리 후 1·2·3회는 각각 1초·5초·30초, 4~10회는 매번 5분 뒤에 재시도한다. 성공하면 종료하고 10회째도 실패하면 DLQ로 보낸다. |
| 형식 오류·미지원 `schemaVersion` 등 반복해도 해결되지 않는 규격 오류 | 재시도 없이 자기 그룹의 DLQ로 보낸다. |
| 정상적인 업무 거절 | 재시도·DLQ·장애 집계에서 제외한다. `processed_event`를 쓰는 서비스는 처리 완료를 기록한 뒤 오프셋을 커밋하고, 쓰지 않는 서비스는 오프셋만 커밋한다. |

최초 1회와 최대 10회 재시도를 합쳐 총 11회다. `common:event`의 `RetryTopicConfiguration`에서 사용자 정의 간격과 [최초 시도를 포함하는 횟수](https://docs.spring.io/spring-kafka/reference/retrytopic/features.html)(`maxAttempts(11)`)를 함께 검증한다. 재시도·DLQ 전송에 실패하면 원본 또는 직전 재시도 토픽의 오프셋을 먼저 커밋하지 않고 실패를 알린다. 이 횟수는 Outbox 발행 재시도와 구분한다. [Outbox의 FAILED](https://github.com/MoDuTa/backend/blob/21e100da214ecac21b3916f029e4d734cf437027/docs/공통_API·DB규격.md#L285)와 관련된 발행 측 실패 토픽의 이름·주체·권한은 별도 협의한다.

- **인프라팀**은 그룹별 DLQ 적체와 가장 오래된 미처리 건, 컨슈머 그룹·오프셋과 전송 장애를 감시하고 경보를 보낸다. 서비스에서 `EV-COM-01`을 별도 발행하지 않는다. 지표 수집 방식에 따라 대상 토픽·그룹 `Describe` 등 최소 권한을 검토한다. DLQ 소비자가 없으면 소비 지연만으로 적체를 판단할 수 없으므로 유입량과 미처리 내역도 대조한다.
- **백엔드팀**은 원인을 분석·수정하고 `common:event`의 재처리 도구를 관리한다. 원본 토픽으로 다시 보내면 다른 구독자도 받을 수 있으므로 지자체·대상 그룹·영향 범위를 확인한다. 업무 멱등 키와 버전을 대조해 중복 지급·청구와 다른 그룹의 중복 처리를 막는다. 로그와 알림에는 민감한 이벤트 원문을 남기지 않는다.
- **용량 검토** 시 원본과 수신 그룹 조합마다 재시도 4개와 DLQ 1개를 가정한다. 반복되는 5분 간격에 한 토픽을 재사용하는지는 실험으로 확인한다. 전체 파티션 수와 단일 브로커의 디스크 사용량·여유를 다시 계산하고 보존 기간과 경보 임계치는 측정 후 협의한다.

## 반납과 이벤트 처리

[WBS 4.3.1.3.3 로컬 연동 시험](../../../scripts/kafka-outbox/README.md)은 PostgreSQL 16.16과 Kafka 4.4.0 단일 KRaft 브로커를 Compose 내부 네트워크에서 실행한다. [EV-RNT-03 대여 종료](https://github.com/MoDuTa/backend/blob/95d9b363132b30b1c6329e0fd5a0ac7d595951ec/docs/rental/Rent_API명세서.md#ev-rnt-03)를 기준으로 서울·대전의 `ride-ended` 발행 ACK와 중앙 소비 그룹의 커밋 오프셋을 확인한다. 최초 이력과 발행을 이벤트 ID로 연결하고, Mileage 모의 소비는 대여별 최초 종료·정정 기록으로 중복을 막는다. 지역 불일치는 계약 오류로 가정해 실패 토픽 ACK 전에는 원본 위치를 유지하며, 이후 동일 파티션의 정상 반납 처리를 확인한다. 반납·적립 업무는 모의 처리하고 로컬 통신은 평문을 사용한다. AWS 시험 후보 4.3.2와 SASL_SSL·SCRAM, TLS 및 ACL은 별도 승인 후 검증한다.

[WBS 4.3.1.3.4·4.3.1.3.5 장애 복구 시험](../../../scripts/kafka-outbox/recovery.md)은 소비자 중단에 따른 파티션별 적체와 브로커 중단에 따른 Outbox 대기를 구분한다. 같은 브로커와 볼륨으로 재기동한 뒤 기존 그룹의 커밋부터 이어 읽는다. 재발행한 메시지 수와 적립 횟수를 따로 센다.

[백엔드 PR #14](https://github.com/MoDuTa/backend/pull/14) 이후 갱신된 [공통 규격 4·10장](https://github.com/MoDuTa/backend/blob/95d9b363132b30b1c6329e0fd5a0ac7d595951ec/docs/공통_API·DB규격.md)과 [Rental API 4장](https://github.com/MoDuTa/backend/blob/95d9b363132b30b1c6329e0fd5a0ac7d595951ec/docs/rental/Rent_API명세서.md#L3306-L3314)을 기준으로 아래 업무 키를 정리했다. 실환경 시험 전에 서비스 구현과 운영 합의를 다시 확인한다.

지역 Rental은 업무 변경과 Outbox를 같은 PostgreSQL 트랜잭션에 저장한다. 브로커 응답을 받기 전에 완료로 표시하지 않는다. 같은 Outbox 행을 재시도할 때 `eventId`를 유지한다. 소비자는 업무 키로 중복·순서를 판정하고 처리 기록과 업무 변경을 함께 커밋한 뒤 오프셋을 커밋한다. 토픽 접두사 `{tenantId}.rental.`와 봉투·자원의 소속을 대조한다.

| 이벤트와 토픽 접미사 | Kafka 키 | 지자체 내 업무 멱등 키 | 수신 처리 |
| --- | --- | --- | --- |
| EV-RNT-02 `fee-confirmed` | `rentalId` | `rentalId + feeRevision` | Billing과 중앙 Rental은 첫 확정(1)과 더 큰 정정 차수를 구분한다. 같은 차수의 업무 재송신은 새 ID여도 중복 청구하지 않는다. |
| EV-RNT-03 `ride-ended` | `rentalId` | `rentalId + isCorrection` | 최초 종료는 `false`, 도난 전환을 단말 증거로 반납 정정할 때 한 번만 `true`다(D-RNT-102). 요금 차수 변경만으로 종료를 추가하지 않는다. |
| EV-RNT-05 `station-stock-changed` | `stationId` | `stationId + stockSeq + isResend` | Station은 대여 가능 수 `availableCount`의 총량을 반영한다. 재계산 결과는 아래 기준으로 대조한다. |

[Station F-STN-06](https://github.com/MoDuTa/backend/blob/95d9b363132b30b1c6329e0fd5a0ac7d595951ec/docs/station/Station_API명세서.md#L1884), [Mileage F-MIL-06·12](https://github.com/MoDuTa/backend/blob/95d9b363132b30b1c6329e0fd5a0ac7d595951ec/docs/mileage/Mileage_API명세서.md#L1292-L1298)와 [지역 Prediction F-PRD-03](https://github.com/MoDuTa/backend/blob/95d9b363132b30b1c6329e0fd5a0ac7d595951ec/docs/prediction/Prediction_API명세서.md#L1128-L1130)의 결과를 각각 확인한다. Prediction은 같은 재고 차수의 재전송을 대조하고 최초 정상 반납만 센다. Statistics도 정정 종료를 중복 집계하지 않는다. 재시도·실패 토픽을 거치면 순서가 바뀔 수 있다. [수신 재시도와 DLQ 운영](#수신-재시도와-dlq-운영)에 따라 업무 키와 버전을 다시 대조한다.

## 배포 전 루트 볼륨 검사

AWS 사용 승인 후 배포 담당자는 환경 루트에서 **전체 계획을 저장한 뒤 적용 승인 전에** [검사기](../../../scripts/check_kafka_changes.py)를 실행한다. 예시는 저장소 루트에서 demo의 저장 계획 절대 경로를 `PLAN`으로 받은 경우다.

```bash
set -eo pipefail
terraform -chdir=terraform/environments/demo show -json "$PLAN" |
  python3 -B scripts/check_kafka_changes.py --environment demo
```

- `module.kafka[0].aws_instance.this`의 `root_block_device[0].volume_size`를 비교한다. sandbox 모의 시험에서는 신규 생성·동일 크기·20→30GiB는 용량 조건 안에서 허용하고 30→20GiB는 거부한다. demo는 30GiB 고정이다. AMI 최솟값 검사는 기존 볼륨 축소를 감지하지 못한다.
- **일반 배포**에서는 검사기 종료 코드 0(일반 검사 통과)일 때만 다른 변경 검사와 승인을 거쳐 **검사한 동일 저장 계획**을 적용 대상으로 검토한다. 코드 1(위험 변경 감지), 코드 2(입력 불완전·용량 미확정 등 검증 불가) 또는 파이프라인 실패 시 중단한다. 외부 삭제(`resource_drift`) 후 재생성도 차단한다. 코드 1을 일괄 허용하지 않는다. 계획을 다시 만들면 다시 검사하고 승인받는다.
- 부분 계획을 사용하지 않는다. 저장 계획과 민감한 계획 JSON·상태 파일은 접근을 제한하고 Git에 등록하거나 로그에 출력하지 않는다. 로컬 회귀 검사는 합성 입력만 시험하며 배포 경로에 자동 연결되어 있지 않다. [승인된 최종 폐기](#승인된-최종-폐기)는 일반 배포와 별도로 심사한다.
- [EBS는 기존 볼륨 축소를 지원하지 않는다](https://docs.aws.amazon.com/ebs/latest/userguide/ebs-modify-volume.html). 용량 오입력은 원래 값으로 되돌린다. 축소가 꼭 필요하면 자동 교체를 금지하고 별도 이전·비용 승인을 받는다. 유입과 발행을 중지하고 미처리 내역과 오프셋을 기록한 뒤 브로커를 정상 종료한다. 원본 루트를 보존하고 로그·내부 토픽·KRaft 메타데이터·`meta.properties`를 일관된 시점에 백업한다.
- 더 작은 새 저장소에 실제 사용량과 여유가 들어가는지 확인하고 격리된 환경에서 파일 단위 이전과 복원을 시험한다. 원본과 복제본을 동시에 서비스하지 않는다. 식별자·권한·정족수·오프셋·업무 결과를 대조하고 클라이언트 전환을 승인한다. 실패하면 새 기동을 중지하고 원본으로 복귀한다. 전환 후 쓰기가 있었다면 누락분을 먼저 대조·복구한다. 검증과 폐기 승인 전까지 원본을 유지한다.

## 재시작과 폐기

**EBS 루트 한 개에 OS·로그·KRaft 메타데이터를 함께 저장한다.** demo 총 30GiB 안에서 별도 데이터 디스크의 용량 분배·마운트·재연결을 피했다. [gp3 기본 성능](https://docs.aws.amazon.com/ebs/latest/userguide/general-purpose.html)은 3,000 IOPS와 125MiB/s다. 같은 볼륨을 쓰므로 로그 포화가 OS에도 영향을 주고 인스턴스 종료 시 데이터까지 잃는다.

| 상황 | 유지 여부와 조치 |
| --- | --- |
| Kafka 프로세스 재시작 | 같은 경로와 식별자를 사용한다. 정상 종료 후 재기동하고 미처리 오프셋부터 재개한다. |
| EC2 재부팅 | 루트와 로그를 유지한다. systemd 기동 전 볼륨·파일 권한과 메타데이터를 확인한다. |
| EC2 중지·재기동 | 다음 시험에 재사용할 때는 기존 입력을 유지하고 EC2만 중지한다. `kafka = null` 전환과 입력 제거를 금지한다. 같은 EBS에 로그와 KRaft 메타데이터를 보존하고 [중지 기간의 EBS 비용](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/ec2-instance-lifecycle.html)을 확인한다. |
| EC2 교체 | AMI·서브넷 변경 등으로 교체하면 기존 루트가 삭제된다. 교체 계획을 중단하고 별도 이전과 복구를 검토한다. 새 디스크에는 이전 데이터가 없다. |
| 시험일 종료 | [공통 종료 절차](../../../README.md#공통-종료)에 따라 요청·발행을 멈추고 처리 결과를 대조한다. 브로커를 정상 종료하고 중지 상태와 추가 비용 승인을 기록한다. |
| 최종 Terraform 폐기 | 전체 시험이 끝나면 [승인된 최종 폐기](#승인된-최종-폐기) 절차를 따른다. 일시 중지와 달리 EC2와 루트 EBS를 삭제한다. |

`delete_on_termination = true`다. [종료 시 루트도 삭제](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/preserving-volumes-on-termination.html)되므로 **`kafka = null` 또는 입력 제거는 EC2와 볼륨을 삭제하는 계획**이다. 별도 보존 옵션, 스냅샷 자동 생성이나 삭제 전 자동 승인 기능은 없다. 오프셋 누락, 처리 실패 또는 결과 불일치가 있으면 종료를 중단한다. 이미 발행한 이벤트는 Outbox만으로 전부 복구된다고 가정하지 않는다.

다음 시험일에는 기존 볼륨인지 새 저장소인지 먼저 판별한다. 재기동 후 볼륨 ID·사설 주소·인증서와 만료 여부, 브로커 상태·KRaft 정족수와 소비 오프셋을 대조한다. 재구축한 경우 새 클러스터와 토픽·인증·ACL·소비 위치를 복원한다. TLS와 이벤트 처리 결과를 확인한 뒤 요청을 재개한다.

### sandbox 인스턴스 유형 변경

**회귀 시험용 모의 사례다.** 아래 절차는 단일 브로커의 중단 위험을 설명하기 위한 운영 참고 자료다. sandbox의 실제 인스턴스를 생성·변경하지 않으며 demo는 `t3.medium`으로 고정한다.

루트 20GiB를 유지하고 `t3.small`에서 `t3.medium`으로 유형만 바꾸는 `update`는 [루트 볼륨 검사](#배포-전-루트-볼륨-검사)에서 코드 0이어도 **전체 발행·소비가 중단된다.** [AWS Provider 6.25.0의 유형 변경](https://github.com/hashicorp/terraform-provider-aws/blob/v6.25.0/internal/service/ec2/ec2_instance.go#L1556-L1574)은 [EC2 중지 → 유형 변경 → 재기동](https://github.com/hashicorp/terraform-provider-aws/blob/v6.25.0/internal/service/ec2/ec2_instance.go#L2002-L2022) 순서로 진행된다.

1. 단일 브로커의 점검 시간을 확보하고 신규 업무 유입을 막는다. Outbox를 비우고 발행을 멈춘다. 처리 중인 메시지의 완료와 미처리 건 유무를 확인하고 소비 지연과 파티션별 커밋 오프셋, 루트 볼륨 ID와 KRaft 식별자·정족수 상태를 기록한다. 누락이나 불일치가 있으면 변경을 보류한다.
2. 소비자와 브로커를 정상 종료한 뒤 승인된 동일 저장 계획으로 유형을 변경한다.
3. 재기동 후 루트 볼륨 ID, KRaft 메타데이터와 정족수 상태, 소비 오프셋을 변경 전 기록과 대조한다. 시험 이벤트의 발행·수신이 정상일 때만 업무 유입을 재개한다. 불일치나 오류가 있으면 중단을 유지하고 복구한다.

### 승인된 최종 폐기

AWS 사용 승인 후 **전체 통합 시험과 부하 시험이 모두 끝난 경우**에만 다음 수동 절차를 검토한다. 일반 배포는 중단한 상태로 유지한다. 한 역할이라도 `kafka` 접근을 요청한 상태에서 `kafka = null`로 바꾸면 [노드 접근 정책](../node-access/main.tf)이 비활성 서비스에 대한 접근 요청을 거부한다.

1. **업무 결과를 대조한다.** 신규 업무 유입을 막고 소비자는 유지한다. Outbox 미발행 건과 연쇄 발행·재처리 대상을 모두 처리한 뒤 Kafka 신규 발행을 멈춘다. 소비 그룹별 모든 대상 파티션의 오프셋과 Consumer Lag(`LAG=0`), 미처리 이벤트 및 재고·대여·요금·마일리지 결과를 대조한다. 누락·실패·불일치가 남으면 폐기를 보류한다.
2. **복구 가능성을 확인한다.** Kafka 로그·내부 토픽과 KRaft 메타데이터의 보존 필요성을 결정한다. 소비자와 브로커를 정상 종료하고 보존이 필요하면 승인된 백업을 만든 뒤 격리된 환경에서 복원을 검증한다. 복구 요건을 충족하기 전에는 진행하지 않는다.
3. **Kafka 접근만 먼저 회수한다.** Terraform의 Kafka 구성을 활성 상태로 유지하고 `node_data_access`의 모든 역할에서 `kafka`만 뺀다. `central = ["redis", "kafka"]`는 `central = ["redis"]`로 바꾼다. 마지막 목적지였다면 `central = []`로 역할 키와 노드 SG를 유지한다. [회수 변경](../node-access/README.md#승인-후-추가회수와-복구)만 별도로 계획하고 검사·검토·승인 후 적용한다. 이 단계에는 폐기 예외를 적용하지 않는다.
4. **회수 결과를 확인한다.** SG 변경 직후 [전체 수신 규칙 대조](#전체-수신-규칙-대조)로 해당 노드의 TCP 9092 규칙이 사라지고 승인된 수동 SG 규칙만 남았는지 확인한다. 다른 목적지 접근이 유지되는지 대조하고 기존 연결을 정리한다. 회수한 노드의 신규 연결 차단은 실제 송신 ENI와 SG 허용 경로까지 확인한다. 브로커 종료에 따른 연결 실패만으로 판단하지 않는다. 불일치하면 폐기를 보류한다.
5. **폐기 대상을 확정한다.** AWS 계정·리전·환경과 대상 EC2, 종료 시 함께 삭제될 루트 EBS, 전용 SG 및 수신 규칙의 ID를 기록한다. 다른 서비스와 지자체에 미치는 영향을 확인한다. 회수를 확인한 뒤에만 역할 키 삭제나 다른 서비스 변경 없이 `kafka = null` 전환만 반영한 별도 전체 계획을 저장한다. 파일의 SHA-256을 구한 뒤 [노드 SG 검사](../node-access/README.md#적용-전-노드-sg-참조-검사)와 [루트 볼륨 검사](#배포-전-루트-볼륨-검사)를 실행한다. 노드 SG 검사가 코드 0으로 통과하지 않으면 중단한다.
6. **전체 계획을 별도로 검토한다.** 루트 볼륨 검사기는 첫 위험에서 종료될 수 있다. 계획 JSON 변환이 성공하고 이 검사기 자체가 예상한 Kafka EC2의 단순 삭제(`["delete"]`)로 코드 1을 반환한 경우에만 수동 심사를 시작한다. 전체 자원 변경과 외부 변경 내역을 대조해 지정한 Kafka 폐기 대상 외 변경이 없음을 확인한다. 다른 자원 변경, 볼륨 축소, 교체, 외부 삭제·재생성, 미확정 값, 불완전한 계획은 모두 중단 사유다. **코드 2는 예외 승인할 수 없다.**
7. **동일한 계획에 한해 결정한다.** 지정 승인자는 검토한 저장 계획 파일의 SHA-256을 확인하고 해당 계획의 적용 여부를 결정한다. 승인 기록에는 해시와 대상 목록, 업무 대조·복구 증빙, 결정 근거·승인자·시각을 남긴다. 승인된 경우에만 배포 담당자가 적용 직전 해시를 다시 대조해 해당 파일만 사용한다. 해시가 다르거나 계획을 재생성하면 기존 승인은 무효이며 검사·전체 검토·승인을 다시 받는다.
8. **폐기 결과를 기록한다.** EC2·루트 EBS·전용 SG와 관련 규칙의 삭제 결과, 다른 서비스와 지자체의 동작, 남은 자원·백업과 잔존 비용을 확인해 승인 기록에 남긴다.

## 장애와 재처리 시험

아래는 **모두 AWS 실환경 시험 대기**다. [소비 그룹별](https://kafka.apache.org/43/operations/basic-kafka-operations/) 모든 대상 파티션의 커밋 오프셋과 로그 끝을 비교한다. 유입을 멈춘 뒤 `LAG=0`이어도 처리 오류와 업무 결과까지 대조한다.

| 상황 | 검증과 복구 기준 |
| --- | --- |
| 브로커 중단 | 반납 트랜잭션과 Outbox가 함께 남고 적립이 대기하는지 확인한다. |
| 브로커 재시작 | 기존 Cluster ID와 로그를 확인하고 발행·소비 재개 후 미처리 건을 대조한다. |
| EC2 재기동 | 재부팅과 중지·기동을 각각 시험해 볼륨 ID, 토픽·오프셋과 인증 연결을 확인한다. |
| 발행 실패 | 전송 전 실패와 응답 유실을 구분한다. 같은 이벤트 ID로 재시도하고 중복 처리 여부를 확인한다. |
| 미발행 Outbox 누적 | 건수·최고 대기 시간과 재시도 속도를 관찰한다. 복구 후 순서와 누락을 대조하고 소진되지 않는 건은 격리·알림한다. |
| 소비자 장애 | 업무 커밋 전후와 오프셋 커밋 전 장애를 나눠 재수신 시 처리 기록과 실제 반영 결과를 비교한다. |
| 중복·순서 역전 | 아래 두 시험표의 업무 키, 재고, 원장·잔액과 재처리 결과를 대조한다. |
| Consumer Lag 증가 | 파티션별 처리량·오류와 CPU·디스크를 함께 관찰한다. 보존 기한 이전에 따라잡지 못하면 유입을 제한하고 복구를 우선한다. |
| EBS 여유 공간 부족 | 격리 시험에서 경보와 쓰기 실패를 확인한다. 유입을 멈추고 원인을 해소한다. 로그·메타데이터 수동 삭제나 미승인 증설을 금지한다. |
| 보존 볼륨 복구 | 같은 EC2의 중지 전후로 Cluster ID·로그·오프셋을 비교한다. 초기화 없이 미처리 이벤트부터 재개한다. |
| 루트 볼륨 삭제 후 재구축 | 기존 로그와 소비 위치가 없는 조건이다. 새 클러스터를 준비하고 원본 업무 기록에서 재처리 범위를 승인받아 결과를 대조한다. 복구 근거가 부족하면 요청을 재개하지 않는다. |

### 재고 충돌 복구 시험

각 행은 서울의 시험 대여소 S에 저장한 `stockSeq=8`, `availableCount=4`에서 시작한다. 대전의 같은 번호 S는 별도 기준값으로 고정한다. 아래 입력은 `eventId / stockSeq / availableCount / isResend` 순서다.

| 입력·장애 | Station의 기대 결과와 판정 |
| --- | --- |
| A / 8 / 4 / false 반복 | 일반 중복이다. 수량, 변경·수신 시각과 기존 지연·오류 상태를 유지한다. |
| B / 7 / 9 / false 또는 true | 과거 차수다. 최신 수량·시각을 되돌리거나 충돌을 해제하지 않는다. |
| C / 8 / 6 / false | 같은 차수의 일반 수량 충돌이다. 4를 유지하고 원문과 사유를 남긴다. A를 다시 받아도 미해결이다. |
| C 이후 신규 대여·반납 없음. Rental 원본 8 / 6, 다시 센 값 6 | F-RNT-30이 새 ID D / 8 / 6 / true와 원래 `changedAt`을 보낸다. Station은 같은 차수여도 6으로 보정하고 재조회 결과가 맞으면 해당 충돌을 해제한다. D 반복은 수량을 늘리지 않는다. |
| C 이후 원본 8 / 4, 다시 센 값 4 | 새 ID E / 8 / 4 / true로 기존 수량을 확인한다. 확인된 재계산이므로 충돌 해제가 가능하다. |
| C 이후 재계산 값이 Rental 저장값과 다름 | Rental이 차수를 올려 F / 9 / 5 / false로 발행한다. Station은 더 높은 정상 차수와 총량을 반영해 8차 충돌을 해소한다. 이후 도착한 D는 무시한다. |
| 조회·저장 실패 또는 보정 중 10차 도착 | 오류와 필요한 최고 차수를 보존한다. 복구 후 원본을 다시 읽고 재계산·재처리한다. 9차까지만 저장했으면 10차 지연을 해제하지 않는다. |
| 대전 S의 이벤트가 서울에 도착 | 소속 오류를 기록하고 서울 사본을 변경하지 않는다. 서울 복구 중에도 대전 S의 수량·차수·오류가 그대로인지 확인한다. |

충돌 직후 담당자는 지자체·대여소별로 Rental 원본과 Station 사본을 대조한다. 다음 반납을 기다리지 않고 [F-RNT-30 재계산과 재전송(D-RNT-155)](https://github.com/MoDuTa/backend/blob/ace8f10ec92be80dfac2efad1904646627828c4f/docs/rental/Rent_API명세서.md#L3410-L3425)을 확인한다. 1시간 주기는 협의 중인 제안이다. 원본 조회 실패 시 사본을 임의 수정하지 않고 재시도하며 장기 실패는 담당자에게 알린다.

**완료 기준**은 같은 차수의 재계산 확인 또는 상위 정상 차수 반영 후 최신 차수와 총량이 원본과 일치하고, 해당 충돌과 필요한 최고 차수까지의 지연이 해제되며 다른 지자체에 영향이 없는 것이다. 운영자는 소속·대여소, 재계산 전후 값과 시각, 이벤트 ID·표시, Outbox 상태, 파티션·오프셋, 처리 실패·재시도 기록과 사본 재조회 결과를 남긴다. 민감한 원문은 접근을 제한한다.

### 대여 종료와 요금 정정 시험

각 행은 독립된 시험이다. R은 한 대여 번호, N·C·F1·F2는 서로 다른 `eventId`다. N과 C는 EV-RNT-03의 `(R,false)`와 `(R,true)`, F1과 F2는 EV-RNT-02의 `(R,1)`과 `(R,2)`다. 정상 반납은 `RETURNED`, `isLateReturn=false`이며 반납 적립 자격·예산·한도를 충족한다고 둔다. 원장 건수는 `RETURN`만 센다. 전달 수는 시험에서 해당 소비자에게 전달한 횟수다.

| 입력과 업무 키 | 논리 생성 | Kafka 전달 | 소비 결과와 복구 완료 기준 |
| --- | --- | --- | --- |
| 정상 종료 N | 종료 1 | N 1회 | 최초 종료 기록 1건, 적립 원장 1건과 잔액 증가 1회 |
| N 저장 후 발행 응답 유실, 같은 N 재시도 | 종료 1 | 송신 2회, 중복 전달을 유도해 N 2회 | 동일 Outbox 행이 `SENT`로 완료되고 원장 1건, 잔액 증가 1회. 브로커가 중복을 제거해 1회만 도착해도 결과는 같다. |
| N 업무 커밋 직후 오프셋 커밋 실패 | 종료 1 | 발행 1회, N 소비 2회 | 재소비 후 오프셋이 진전되고 최초 기록과 원장 각 1건, 잔액 증가 1회 |
| N·F1 이후 F2만 도착 | 종료 1, 요금 2 | N·F1·F2 각 1회 | Billing·중앙 Rental에 최신 요금 차수 2 반영. 추가 종료 0건, 기존 원장 1건과 잔액 유지 |
| N이 `THEFT_CONVERTED`, 증거로 정상 반납 정정 C | 종료 2 | N→C 각 1회 | 최초 미적립 0건에서 한 번 재판정해 원장 1건. 최초·정정 기록을 구분하고 이미 적립된 경우 추가 지급 0건 |
| 위 정정 C가 N보다 먼저 도착 | 종료 2 | C→N 각 1회 | C로 원장 1건, 늦은 N은 대조용 최초 기록만 채운다. 적립 취소나 추가 지급 없이 잔액 증가 1회 |
| 브로커 중단으로 N 전송 전 실패, 복구 후 같은 Outbox 행 재발행 | 종료 1 | 장애 중 0회, 복구 후 N 1회 | `PENDING`이 `SENT`로 바뀌고 미발행 0건, 원장 1건과 잔액 증가 1회 |

각 시험에서 `pk_rental_earn`은 대여당 한 행, `uq_ledger_earn`은 적립 구분별 최대 한 건이어야 한다. 정정 후에도 적립 조건을 충족하지 못하면 원장·잔액 증가 모두 0건이다. 이벤트 ID·업무 키로 Outbox 발행 시도, 파티션·오프셋, 소비 이력과 원장 합계를 연결한다. 누락이 있으면 F-MIL-12에서 지자체별 API-RNT-41의 `FIRST_END`와 `CORRECTED`를 따로 대조하고 복구 후 다시 검증한다.

## 비용과 검증 범위

[v0.45 공개 견적](../../../README.md#비용-관리)은 Kafka 한 대를 포함한 전체 EC2·EBS에 구축·통합 54시간 29.28 USD, 부하·복구 18시간 18.53 USD를 반영했다. 시험 사이 공백 489시간 내내 암호화된 gp3 루트 30GiB를 보존하면 EC2를 중지한 동안에도 EBS 비용이 발생한다. EC2 추가 가동, 스냅샷·복원, AZ 간 전송, 관리·관측 경로 비용을 별도로 확인한다.

저장소 루트에서 `./scripts/check-terraform.sh`를 실행한다. [모듈 테스트](tests/)와 [sandbox](../../environments/sandbox/tests/kafka.tftest.hcl)·[demo](../../environments/demo/tests/kafka.tftest.hcl)는 공통 모의 AMI와 모의 AWS 공급자를 사용한다. 실제 리전의 AMI 내용, IAM 권한, 네트워크 통신이나 Kafka 실행은 이 검사로 확인할 수 없다.
