# Kafka 전용 EC2

[환경별 활성화](../../README.md#kafka-활성화) · [검증 체크리스트](../../../docs/infra-implementation-checklist.md#kafka-구축과-시험-종료-전) · [시험 예산](../../../README.md#비용-관리)

중앙·서울·대전 서비스가 대여·반납, 대여소 재고와 마일리지 이벤트를 한 브로커로 전달한다. EKS 워커 교체와 Cluster Autoscaler 축소가 브로커 수명에 영향을 주지 않도록 EKS 밖에 EC2 한 대를 둔다. 지자체별 인스턴스나 관리형 MSK는 51시간 신청 범위에 추가하지 않는다. 설치, 패치, 장애 대응과 로그 복구는 팀이 담당한다.

| 상태 | 범위 |
| --- | --- |
| Terraform 구현 | 승인 AMI 검사, 전용 사설 EC2 한 대, 암호화 루트 볼륨, 전용 SG와 선택적 클라이언트 규칙, 출력과 모의 테스트 |
| 운영 제안 | Kafka·Java 버전, 단일 KRaft 구성, 서비스 실행 방식, 인증·인가 및 보존 정책 |
| 승인 후 검증 | 실제 AMI·인스턴스 가용성, 설치·기동·통신, 장애 복구와 이벤트 재처리, 부하와 비용 |

## 입력과 출력

두 환경에서 `kafka`의 기본값은 `null`이다. 이때 모듈 인스턴스는 0개이며 AMI 조회와 관련 자원 생성이 없고 환경 출력도 `null`이다. 활성화는 EKS·IAM·RDS·Redis·ECR·모델 S3와 독립적이다.

| 구분 | sandbox | demo |
| --- | --- | --- |
| 리전 | 시드니 `ap-southeast-2` | 서울 `ap-northeast-2` |
| EC2 | 승인 후 1대, 유형 필수 | `t3.medium` 1대 |
| gp3 합계 | 승인 용량 필수, AMI 루트 이상 30GiB 이하 | 30GiB 고정 |
| 기존 NAT / EIP | 0 / 0 | 1 / 1 |

| 입력 | 제약 |
| --- | --- |
| `environment`, `vpc_id`, `subnet_id` | 환경 루트가 환경명, 기존 VPC와 `module.network.workload_subnet_ids[0]`을 전달한다. 계정 제한과 리전, 공통 태그는 환경 공급자를 따른다. |
| `ami_id` | 리전별 승인 ID 필수. 이름 검색이나 최신 버전 자동 선택을 사용하지 않는다. |
| `instance_type` | demo는 신청 사양 고정. sandbox는 x86_64와 예산을 고려해 `t3.small`·`t3.medium`으로 후보를 한정했다. 자동 선택이나 무료 제공 가정은 없다. |
| `volume_size` | 전체 EBS 용량을 GiB 정수로 입력한다. sandbox의 30GiB는 모듈 상한이며 실제 승인은 별도다. |
| `client_port` | 현재 TCP 9092만 허용한다. 포트 지정으로 TLS나 인증이 활성화되지는 않는다. |
| `client_security_group_ids` | 서비스 이름과 중복 없는 승인 SG ID의 맵. 기본 `{}`로 수신 규칙이 없다. |
| `eks_cluster_security_group_id` | 환경에서 활성 EKS의 공용 SG를 전달한다. 비활성 시 `null`이다. |
| `kafka.associate_public_ip_address` | 환경 입력에서 `true`를 거부한다. EC2의 공인 IPv4는 항상 비활성이다. |

환경 출력 `kafka`에는 `instance_id`, `instance_type`, `private_ip`, `private_dns`, `availability_zone`, `subnet_id`, `security_group_id`, `client_security_group_ids`, `client_port`, `volume_id`, `volume_size`가 있다. 사설 DNS와 포트는 접속 후보이며 브로커 실행이나 인증 성공을 뜻하지 않는다. 교체 후 클라이언트가 받은 브로커 주소, 인증서 SAN, DNS 해석 및 `advertised.listeners`를 다시 대조한다.

## 네트워크와 AMI 승인

- 기존 데이터 서브넷은 RDS·Redis용으로 인터넷 기본 경로가 없다. 서버 패치와 관리 경로를 별도로 승인할 수 있도록 Kafka는 첫 워크로드 사설 서브넷에 둔다. AZ 순서를 바꾸면 서브넷과 EC2가 교체될 수 있다. 다른 AZ의 클라이언트도 VPC 내부 경로를 이용하며 AZ 간 전송 비용을 확인한다.
- [전용 SG](security.tf)는 승인한 클라이언트 SG의 TCP 9092만 허용한다. CIDR, SSH, 컨트롤러 포트, 추가 EIP, 키 페어와 인스턴스 프로파일을 구성하지 않는다. IMDSv2 토큰을 요구하고 응답 홉 제한은 1이다. 공용 EKS SG는 환경 입력과 수신 규칙 생성 전 조건에서 ID로 차단한다.
- [현재 EKS 워커](../eks/node-groups.tf)는 클러스터 공용 SG만 사용하므로 Kafka에 접근할 수 없다. [서비스별 또는 노드 그룹별 전용 SG](../../README.md#t3-워커를-유지하는-후속-검토안)를 준비하고 소유자·송신 인터페이스 부착·TCP 9092 송신과 클라이언트 인증을 확인할 때까지 허용 목록을 비워 둔다.
- [SG는 상태 기반](https://docs.aws.amazon.com/vpc/latest/userguide/vpc-security-groups.html)이므로 허용된 요청의 응답은 가능하다. 새 송신은 기본 차단한다. demo의 NAT만으로 패키지 다운로드, SSM, 외부 지표 전송이 가능해지지 않는다. sandbox에는 NAT도 없다. 기존 승인 경로에서 접근·인증서 주입·모니터링을 검증할 때까지 활성화를 보류한다. 추가 NAT·Endpoint·관리 호스트나 광범위한 송신 규칙은 만들지 않는다.
- 승인 후 [aws_ami](https://github.com/hashicorp/terraform-provider-aws/blob/v6.25.0/website/docs/d/ami.html.markdown)가 해당 리전에서 지정한 ID만 조회한다. 사용 가능 상태, x86_64, HVM, ENA와 제품 코드 부재를 검사한다. [EC2의 `platform`](https://docs.aws.amazon.com/AWSEC2/latest/APIReference/API_Image.html)은 Linux에서 비어 있으므로 과금 분류인 `platform_details`가 `Linux/UNIX`인 이미지만 허용한다. 소유자 자동 검증은 없다. AMI 승인 시 리전·ID와 `owner_id`를 신뢰하는 배포처의 기록과 대조하고 OS·패치, EBS 암호화 키 사용 권한, 할당량과 AZ별 인스턴스 지원을 확인한다.
- [블록 장치 매핑](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/instance-block-device-mapping.html)은 `root_device_name`과 장치명이 정확히 일치하는 EBS 루트 하나만 허용한다. 이름이 비었거나 루트 크기를 확인할 수 없거나 승인한 전체 용량을 초과하면 중단한다.
- 사전 구성 AMI를 우선 검토한다. Kafka·JDK 바이너리만 포함하고 기존 클러스터 메타데이터, 인증서 개인키나 비밀번호를 복제하지 않는다. 패키지 설치 시에도 검증된 배포처, 서명과 체크섬을 대조하고 승인된 사설 전달 경로를 사용한다. 자동 다운로드나 설치 User Data는 없다.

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
2. [SASL](https://kafka.apache.org/43/security/authentication-using-sasl/)과 [StandardAuthorizer](https://kafka.apache.org/43/security/authorization-and-acls/)를 구성한다. 노드·초기 관리 주체와 애플리케이션 사용자를 분리한다. 기본 거부 후 발행자는 해당 토픽의 Write·Describe, 소비자는 Read·Describe와 해당 그룹 Read만 부여하고 트랜잭션 사용 시 필요한 별도 권한을 확인한다. 인증서·개인키·비밀번호는 승인한 외부 주입·회전 경로로 전달한다. Terraform 입력·상태·출력, AMI, 로그에 넣지 않는다.
3. 전용 비특권 사용자와 systemd 서비스를 준비한다. 저장 경로·권한·볼륨 ID와 `meta.properties`의 Cluster ID, Node ID, 디렉터리별 ID를 대조한다. 오류 시 기동을 중단하고 자동 초기화를 금지한다. 정상 종료 시간을 확보하고 장애 재시작 횟수를 제한한다. 시작 후 정족수 리더, 내부 토픽, TLS·인증 오류와 허용·차단 ACL을 시험한다.
4. [T3](https://aws.amazon.com/ec2/instance-types/t3/)의 2 vCPU와 메모리(small 2GiB, medium 4GiB)를 기준으로 OS·페이지 캐시·JVM 네이티브 메모리 여유를 둔다. demo 힙 1GiB는 초기 시험 제안이다. sandbox의 작은 사양으로 실행이 보장되지 않는다. GC·RSS·OOM, CPU 크레딧, 디스크 지연과 소비 지연을 측정해 systemd 자원 한도와 힙을 조정한다. [Standard 모드](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/burstable-performance-instances-standard-mode.html)로 잉여 크레딧 과금을 피하되 소진 시 처리량 저하를 시험한다.
5. 토픽 수, 파티션 수와 [보존 정책](https://kafka.apache.org/43/configuration/topic-configs/)은 발생량과 재처리 목표에 맞춰 협의한다. `retention.bytes`는 파티션별이며 삭제는 세그먼트 단위다. 설치 후 루트 파일시스템의 실제 가용량을 측정한다. OS와 서비스 로그의 추가 사용량, 메타데이터·내부 토픽, 활성 세그먼트와 삭제 지연에 필요한 여유를 뺀 범위에서 파티션별 보존량 합계를 정한다. 실측 전에는 30GiB 전체를 로그 예산으로 잡지 않는다. 디스크 사용률·inode 여유·증가 속도와 가장 오래된 미처리 이벤트의 나이를 감시하고, 복구 예상 시간보다 먼저 용량이 소진될 전망이면 유입을 중단한다. 149시간 중지 후에도 시간 기준 만료로 로그가 사라질 수 있다.

## 반납과 이벤트 처리

백엔드 등록 명세의 EV-RNT-01·03·05, F-STN-06과 F-MIL-06을 기준으로 한다. 식별자는 실제 Kafka 토픽명이 아니다. 대여 확정(EV-RNT-01)은 Billing과 연동한다. 반납 이후 업무는 다음 흐름을 검증한다.

1. 지역 Rental이 반납을 확정하고 **PostgreSQL의 같은 트랜잭션에 반납 이력과 Outbox 이벤트를 저장**한다. 브로커 장애로 후속 적립이 늦어져도 반납 이력을 잃지 않아야 한다.
2. 커밋 후 발행기가 대여 종료(EV-RNT-03)를 Kafka로 보내고, 대여 가능 수가 변하면 대여소별 재고 변경(EV-RNT-05)을 발행한다. 발행 확인 전에는 완료 처리하지 않는다. 재시도 시 이벤트 ID를 유지한다.
3. Station은 지자체·대여소별 최신 차수의 총대수로 재고를 교체한다. 과거 차수와 같은 차수·같은 수량은 건너뛴다. 같은 차수의 수량이 다르면 덮어쓰지 않고 오류로 대조한다. Prediction의 재고 변경 수신과 Statistics의 대여 종료 수신도 확인한다.
4. Mileage는 정상 반납 여부와 적립 자격·예산·한도를 확인하고 대여·반납 구분별로 적립을 판정한다. 소비자별 이벤트 ID 처리 기록과 업무 변경을 원자적으로 저장한 뒤 오프셋을 커밋한다. 대여 번호와 적립 구분(`RENT`·`RETURN`)별 중복을 막아야 한다. Kafka의 전달 설정만으로 업무 중복을 방지할 수 없다.
5. 원본 반납 건에서 이벤트 ID를 추적해 Outbox, 파티션·오프셋, 소비 결과, 재고 차수, 적립 원장·잔액과 후속 알림을 대조한다. 서울과 대전의 동일 번호 대여소를 교차 시험한다.

**백엔드 협의** — EV-RNT-03 송신 멱등 키는 등록본과 후속 요청본의 확정 차수 포함 여부가 다르다. 계약 버전과 키 형식을 대조한다. 토픽명·스키마, 파티션 순서 키, 소비 그룹과 오프셋 시작점, 미발행 재시도 한도, 실패 이벤트 격리·알림·원본 재처리 책임을 합의한다. 이 모듈은 애플리케이션과 Outbox 코드를 변경하지 않는다.

## 재시작과 폐기

**EBS 루트 한 개에 OS·로그·KRaft 메타데이터를 함께 저장한다.** demo 총 30GiB 안에서 별도 데이터 디스크의 용량 분배·마운트·재연결을 피했다. [gp3 기본 성능](https://docs.aws.amazon.com/ebs/latest/userguide/general-purpose.html)은 3,000 IOPS와 125MiB/s다. 같은 볼륨을 쓰므로 로그 포화가 OS에도 영향을 주고 인스턴스 종료 시 데이터까지 잃는다.

| 상황 | 유지 여부와 조치 |
| --- | --- |
| Kafka 프로세스 재시작 | 같은 경로와 식별자를 사용한다. 정상 종료 후 재기동하고 미처리 오프셋부터 재개한다. |
| EC2 재부팅 | 루트와 로그를 유지한다. systemd 기동 전 볼륨·파일 권한과 메타데이터를 확인한다. |
| EC2 중지·재기동 | Terraform 입력을 유지한다. 같은 EBS로 기동해 ID·사설 주소·인증서와 만료 여부를 확인한다. [중지 중에도 EBS 요금](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/ec2-instance-lifecycle.html)이 남는다. |
| EC2 교체 | AMI·서브넷 변경 등으로 교체되면 기존 루트가 삭제된다. 보존 필요 시 교체를 보류하고 승인된 백업·복원 방법을 먼저 시험한다. 새 디스크에는 이전 데이터가 없다. |
| 시험일 종료 | [공통 종료 절차](../../../README.md#공통-종료)로 요청·발행을 멈추고 처리 결과를 대조한다. 보존이 필요 없고 삭제 승인까지 받았을 때만 Kafka 입력 제거를 별도 검토한다. 보존 시험은 중지 상태와 추가 비용 승인을 기록한다. |
| 최종 Terraform 폐기 | 미처리 건, 복구 필요성, 삭제 대상 EC2·볼륨·SG와 다른 서비스 영향을 확인한다. 삭제 승인 후 종료와 볼륨 삭제 결과, 별도 백업과 잔존 비용을 확인한다. |

`delete_on_termination = true`다. [종료 시 루트도 삭제](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/preserving-volumes-on-termination.html)되므로 **`kafka = null` 또는 입력 제거는 EC2와 볼륨을 삭제하는 계획**이다. 별도 보존 옵션, 스냅샷 자동 생성이나 삭제 전 자동 승인 기능은 없다. 오프셋 누락, 처리 실패 또는 결과 불일치가 있으면 종료를 중단한다. 이미 발행한 이벤트는 Outbox만으로 전부 복구된다고 가정하지 않는다.

다음 시험일에는 기존 볼륨인지 새 저장소인지 먼저 판별한다. 보존한 경우 메타데이터와 오프셋을 대조하고, 재구축한 경우 새 클러스터와 토픽·인증·ACL·소비 위치를 복원한다. 사설 접속 주소, TLS와 이벤트 처리 결과를 확인한 뒤 요청을 재개한다.

## 장애와 재처리 시험

아래는 **모두 실제 시험 대기**다. [소비 그룹별](https://kafka.apache.org/43/operations/basic-kafka-operations/) 모든 대상 파티션의 커밋 오프셋과 로그 끝을 비교한다. 유입을 멈춘 뒤 `LAG=0`이어도 처리 오류와 업무 결과까지 대조한다.

| 상황 | 검증과 복구 기준 |
| --- | --- |
| 브로커 중단 | 반납 트랜잭션과 Outbox가 함께 남고 적립이 대기하는지 확인한다. |
| 브로커 재시작 | 기존 Cluster ID와 로그를 확인하고 발행·소비 재개 후 미처리 건을 대조한다. |
| EC2 재기동 | 재부팅과 중지·기동을 각각 시험해 볼륨 ID, 토픽·오프셋과 인증 연결을 확인한다. |
| 발행 실패 | 전송 전 실패와 응답 유실을 구분한다. 같은 이벤트 ID로 재시도하고 중복 처리 여부를 확인한다. |
| 미발행 Outbox 누적 | 건수·최고 대기 시간과 재시도 속도를 관찰한다. 복구 후 순서와 누락을 대조하고 소진되지 않는 건은 격리·알림한다. |
| 소비자 장애 | 업무 커밋 전후와 오프셋 커밋 전 장애를 나눠 재수신 시 처리 기록과 실제 반영 결과를 비교한다. |
| 중복 이벤트 | 동일 반납을 반복 전달해 적립 구분별 지급이 최대 한 번인지, 잔액·총액과 Station 재고가 일치하는지 확인한다. |
| Consumer Lag 증가 | 파티션별 처리량·오류와 CPU·디스크를 함께 관찰한다. 보존 기한 이전에 따라잡지 못하면 유입을 제한하고 복구를 우선한다. |
| EBS 여유 공간 부족 | 격리 시험에서 경보와 쓰기 실패를 확인한다. 유입을 멈추고 원인을 해소한다. 로그·메타데이터 수동 삭제나 미승인 증설을 금지한다. |
| 보존 볼륨 복구 | 같은 EC2의 중지 전후로 Cluster ID·로그·오프셋을 비교한다. 초기화 없이 미처리 이벤트부터 재개한다. |
| 루트 볼륨 삭제 후 재구축 | 기존 로그와 소비 위치가 없는 조건이다. 새 클러스터를 준비하고 원본 업무 기록에서 재처리 범위를 승인받아 결과를 대조한다. 복구 근거가 부족하면 요청을 재개하지 않는다. |

## 비용과 검증 범위

통합 35시간 1.96 USD와 부하 16시간 0.88 USD를 더한 Kafka EC2·EBS **2.84 USD**는 기존 세전 206.04 USD에 포함된다. 시험 사이 149시간 동안 EBS 보존, EC2 추가 가동, 스냅샷·복원, AZ 간 전송, 관리·관측 경로와 sandbox 사용은 추가 비용을 확인한다.

저장소 루트에서 `./scripts/check-terraform.sh`를 실행한다. [모듈 테스트](tests/)와 [sandbox](../../environments/sandbox/tests/kafka.tftest.hcl)·[demo](../../environments/demo/tests/kafka.tftest.hcl)는 공통 모의 AMI와 모의 AWS 공급자를 사용한다. 실제 리전의 AMI 내용, IAM 권한, 네트워크 통신이나 Kafka 실행은 이 검사로 확인할 수 없다.
