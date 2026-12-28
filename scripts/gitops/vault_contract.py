"""Render reviewed, value-free Vault inputs. No network, credentials or apply mode."""

import argparse
import base64
import json
import re
from dataclasses import dataclass

from catalog import UNITS, dump, require
from manifests import schemas, validate_documents
from vault_platform import VSO_ACCOUNT, validate_vso

VSO = "secrets.hashicorp.com/v1beta1"
RBAC = "rbac.authorization.k8s.io"
MOUNT = "moduta"
HASH_PATH = "demo/internal-token-hashes"
AUTH = "kubernetes"
DB = "SPRING_DATASOURCE_PASSWORD"
FLYWAY = "SPRING_FLYWAY_PASSWORD"
REDIS = "SPRING_DATA_REDIS_PASSWORD"
TOKEN = "MODUTA_INTERNAL_TOKEN"
SIMULATOR = "MODUTA_SIMULATOR_ENCRYPTION_KEYS_V1"
EXTERNAL = {"account": ("MODUTA_ACCOUNT_OCTOMO_API_KEY",), "notification": ()}
REDIS_USERS = {"account", "gateway", "tenant", "policy", "station", "integration"}
NAMESPACES = tuple(dict.fromkeys(u.namespace for u in UNITS.values()))
SENDERS = tuple(sorted(u.name + "." + u.namespace for u in UNITS.values() if u.key != "admin-web"))
# No confirmed SPRING_KAFKA_* credential name yet. Exercise the entire branch only in tests.
LAB_KEY = "SPRING_KAFKA_LAB_ONLY"
PENDING = {
    "account": "공동 서명·JWT·개인정보·검색·대조·복구·소셜",
    "gateway": "요청 한도·해시 소비", "billing": "공동 서명", "policy": "증빙",
    "notification": "푸시·외부 키", "rental-regional": "서명·봉인·세션",
    "prediction": "AI 전용 인증", "statistics": "고정 솔트",
    "admin-web": "세션·Redis", "integration": "Redis 사용 구현",
}

# VSO renews its own short-lived login. No access to other tokens or default policy.
SELF = ('path "auth/token/lookup-self" { capabilities = ["read"] }\n'
        'path "auth/token/renew-self" { capabilities = ["update"] }\n'
        'path "auth/token/revoke-self" { capabilities = ["update"] }\n')


@dataclass(frozen=True)
class Supply:
    namespace: str
    address: str
    kind: str
    name: str
    path: str
    keys: tuple[str, ...]

    @property
    def auth(self):
        service = self.address.split(".")[0]
        if self.kind == "replay":
            return "vso-kafka-replay"
        return "vso-" + service + ("-flyway" if self.kind == "flyway" else "-app")


def supplies(uid, *, lab=False):
    require(uid in UNITS, "unknown deployment unit")
    u = UNITS[uid]
    if u.key == "admin-web":
        return []
    address = u.name + "." + u.namespace
    keys = [TOKEN]
    if u.db:
        keys.append(DB)
    if u.key in REDIS_USERS:
        keys.append(REDIS)
    if u.key == "simulator":
        keys.append(SIMULATOR)
    if lab and u.key != "gateway":
        keys.append(LAB_KEY)

    def entry(kind, suffix, path, allowed):
        return Supply(u.namespace, address, kind, u.name + suffix, path, tuple(allowed))

    result = [entry("app", "-secrets", "demo/" + address, keys),
              entry("hashes", "-token-hashes", HASH_PATH, SENDERS)]
    if u.db:
        result.append(entry("flyway", "-flyway", "demo/flyway/" + address, [FLYWAY]))
    if EXTERNAL.get(u.key):
        result.append(entry("external", "-external", "demo/external/" + address, EXTERNAL[u.key]))
    return result


def replay(ns, *, lab=False):
    require(ns in NAMESPACES, "unknown namespace")
    return Supply(ns, "kafka-replay." + ns, "replay", "kafka-replay",
                  "demo/kafka-replay/" + ns, (LAB_KEY,) if lab else ())


def patterns(keys):
    require(keys and len(set(keys)) == len(keys), "empty/duplicate key set")
    # Valid for RE2 and Python. Never match a substring or interpret an address dot.
    return ["^" + key.replace(".", r"\.") + "$" for key in keys]


def resource(version, kind, ns, name, **body):
    return dict(apiVersion=version, kind=kind, metadata=dict(namespace=ns, name=name), **body)


def static(s):
    transformation = dict(excludeRaw=True, includes=patterns(s.keys))
    destination = dict(name=s.name, create=True, overwrite=False, transformation=transformation)
    return resource(VSO, "VaultStaticSecret", s.namespace, s.name, spec=dict(
        vaultAuthRef=s.auth, type="kv-v2", mount=MOUNT, path=s.path, refreshAfter="5m",
        hmacSecretData=True, destination=destination, rolloutRestartTargets=[]))


def access(ns, subjects, targets):
    # The API cannot apply resourceNames to top-level creates. Restrict admission separately.
    rules = [
        dict(apiGroups=[""], resources=["events"], verbs=["create", "patch"]),
        dict(apiGroups=[""], resources=["serviceaccounts"], verbs=["get"], resourceNames=subjects),
        dict(apiGroups=[""], resources=["serviceaccounts/token"], verbs=["create"], resourceNames=subjects),
        dict(apiGroups=[""], resources=["secrets"], verbs=["get"], resourceNames=["vault-ca"]),
        dict(apiGroups=[""], resources=["secrets"], verbs=["create"]),
        dict(apiGroups=[""], resources=["secrets"], verbs=["get", "update"], resourceNames=targets),
    ]
    for kind, names in (("vaultauths", subjects), ("vaultconnections", ["moduta-vault"]),
                        ("vaultstaticsecrets", targets)):
        rules.append(dict(apiGroups=["secrets.hashicorp.com"], verbs=["update", "patch"],
                          resources=[kind, kind + "/status", kind + "/finalizers"], resourceNames=names))
    yield resource(RBAC + "/v1", "Role", ns, "vso-sync", rules=rules)
    yield resource(RBAC + "/v1", "RoleBinding", ns, "vso-sync",
                   roleRef=dict(apiGroup=RBAC, kind="Role", name="vso-sync"),
                   subjects=[dict(kind="ServiceAccount", namespace="vault-secrets-operator", name=VSO_ACCOUNT)])


def policy(paths, capability):
    return "".join('path "moduta/data/' + p + '" {\n  capabilities = ["' + capability + '"]\n}\n'
                   for p in sorted(paths))


def bundle(*, lab=False):
    """Bootstrap input for platform administrators, separate from Argo desired state."""
    data = dict(config=dict(kubernetes_host="https://kubernetes.default.svc:443",
                            disable_local_ca_jwt=False, disable_iss_validation=True),
                policies={}, roles={}, resources=[], pendingReplay={})
    items = data["resources"]
    for ns in NAMESPACES:
        items.append(resource(VSO, "VaultConnection", ns, "moduta-vault", spec=dict(
            address="https://vault.vault.svc:8200", tlsServerName="vault.vault.svc",
            caCertSecretRef="vault-ca", skipTLSVerify=False)))
        rows = [s for u in UNITS.values() if u.namespace == ns for s in supplies(u.id, lab=lab)]
        resend = replay(ns, lab=lab)
        if resend.keys:
            rows.append(resend)
        else:
            # No Kubernetes login, TokenRequest grant, or Vault reader until key agreement.
            data["pendingReplay"][ns] = dict(path=resend.path, destination=resend.name, auth=resend.auth)
        # Runtime SAs have no Vault role. Reconcile separately from the VSO login SAs.
        for name in sorted({s.auth.removeprefix("vso-") for s in rows}):
            items.append(resource("v1", "ServiceAccount", ns, name, automountServiceAccountToken=False))
        subjects = sorted({s.auth for s in rows})
        for sa in subjects:
            role = ns + "-" + sa
            paths = [s.path for s in rows if s.auth == sa]
            data["policies"][role] = SELF + policy(paths, "read")
            data["roles"][role] = dict(bound_service_account_names=[sa],
                                       bound_service_account_namespaces=[ns], audience="vault",
                                       token_policies=[role], token_no_default_policy=True,
                                       token_ttl="10m", token_max_ttl="30m")
            items.append(resource("v1", "ServiceAccount", ns, sa, automountServiceAccountToken=False))
            login = dict(role=role, serviceAccount=sa, audiences=["vault"], tokenExpirationSeconds=600)
            items.append(resource(VSO, "VaultAuth", ns, sa, spec=dict(
                vaultConnectionRef="moduta-vault", method="kubernetes", mount=AUTH, kubernetes=login)))
        for s in rows:
            if s.kind == "external":
                data["policies"]["patch-" + s.address] = policy([s.path], "patch")
        items.extend(access(ns, subjects, sorted(s.name for s in rows)))
        items.extend(static(s) for s in rows)
    return data


def parse_policy(text):
    """Accept the complete, deliberately tiny HCL dialect emitted above."""
    text = text.removeprefix(SELF)
    block = re.compile(r'path "moduta/data/(demo/[a-z0-9.-]+(?:/[a-z0-9.-]+)?)" '
                       r'\{\n  capabilities = \["(read|patch)"\]\n\}\n')
    entries = {}
    pos = 0
    while pos < len(text):
        match = block.match(text, pos)
        require(match and match[1] not in entries and ".." not in match[1], "unexpected Vault ACL")
        entries[match[1]] = match[2]
        pos = match.end()
    require(entries, "empty ACL")
    return entries


def validate(data, *, lab=False):
    # Type-strict comparison rejects implicit defaults, templated output keys, foreign
    # references and extra grants, including additions that are valid per the CRDs.
    require(json.dumps(data, sort_keys=True) == json.dumps(bundle(lab=lab), sort_keys=True),
            "unapproved bootstrap change")
    validate_documents([r for r in data["resources"] if r["apiVersion"] != VSO], schemas())
    policies = {k: parse_policy(v) for k, v in data["policies"].items()}
    destinations, sources, logins = set(), set(), {}
    for r in data["resources"]:
        if r["apiVersion"] != VSO:
            continue
        validate_vso(r)
        ns, name = r["metadata"]["namespace"], r["metadata"]["name"]
        spec = r["spec"]
        if r["kind"] == "VaultAuth":
            login = spec["kubernetes"]
            bound = data["roles"][login["role"]]
            require(bound["bound_service_account_namespaces"] == [ns]
                    and bound["bound_service_account_names"] == [login["serviceAccount"]]
                    and bound["token_policies"] == [login["role"]], "login scope mismatch")
            logins[ns, name] = login["role"]
        if r["kind"] != "VaultStaticSecret":
            continue
        dest = spec["destination"]
        path = spec["path"]
        require((ns, dest["name"]) not in destinations and dest["name"] == name, "duplicate writer")
        destinations.add((ns, name))
        require(path not in sources or path == HASH_PATH, "duplicate private path")
        sources.add(path)
        acl = policies[logins[ns, spec["vaultAuthRef"]]]
        require(acl.get(path) == "read" and set(acl.values()) == {"read"}, "ACL mismatch")


def filtered(transformation, source):
    """Only the operator's plain includes subset. Templates bypass includes, so reject them."""
    require(set(transformation) == {"excludeRaw", "includes"} and transformation["excludeRaw"] is True
            and transformation["includes"], "unsupported transformation")
    return {k: v for k, v in source.items()
            if any(re.fullmatch(p, k) for p in transformation["includes"])}


def verify_projection(s, transformation, source):
    """Offline checks on synthetic input only. Never accept extra template outputs."""
    require(transformation == dict(excludeRaw=True, includes=patterns(s.keys)), "unsafe transformation")
    projected = filtered(transformation, source)
    require(set(source) == set(projected) == set(s.keys), "unapproved or missing key")
    require(all(type(v) is str and v.strip() for v in projected.values()), "invalid field")
    if SIMULATOR in projected:
        try:
            raw = base64.b64decode(projected[SIMULATOR], validate=True)
        except ValueError:
            raise ValueError("invalid simulator encoding") from None
        require(len(raw) == 32 and base64.b64encode(raw).decode() == projected[SIMULATOR],
                "invalid simulator key")
    if s.kind == "hashes":
        seen = set()
        for value in projected.values():
            require(value.isascii(), "unsupported hash delimiter")
            parts = re.split(r"[\s,]+", value.strip(), flags=re.ASCII)
            require(1 <= len(parts) <= 2 and len(set(parts)) == len(parts)
                    and not seen.intersection(parts)
                    and all(re.fullmatch("[a-f0-9]{64}", v) for v in parts),
                    "invalid digest files")
            seen.update(parts)
    return tuple(sorted(projected))


def blockers(u):
    missing = [PENDING[u.key]] if u.key in PENDING else []
    if u.db:
        missing.append("Kafka 인증 키")
    return missing


def matrix():
    lines = ["# 서비스별 공급 대조표", "",
             "생성 기준은 [카탈로그](../scripts/gitops/catalog.py)와 [공급 정의](../scripts/gitops/vault_contract.py)다. "
             "저장소 루트에서 `python3 scripts/gitops/vault_contract.py matrix`로 재현한다. "
             "모든 행은 승인 전 후보이며 [소비 규격](vault-compatibility.md)과 [전환 절차](vault.md)를 함께 확인한다.",
             "", "## 배포 단위와 권한", "",
             "기존 실행 SA는 유지한다. VSO 전용 SA는 업무, Flyway 순서다. 역할과 읽기 정책 이름은 각각 "
             "`{네임스페이스}-{VSO 전용 SA}`다. 기존 Secret은 runtime, hashes, DB, Flyway 순이다. "
             "선택 키는 전부 없으며 추가 키는 별도 심사한다.", "",
             "| 서비스 | 네임스페이스 | 배포 단위 | 기존 실행 SA | VSO 전용 SA | 기존 Secret | 미확정 항목 | 호환성 |",
             "|---|---|---|---|---|---|---|---|"]
    for u in UNITS.values():
        old = [u.name + "-app"]
        names = [] if u.key == "admin-web" else [u.name + "-runtime", u.name + "-hashes"]
        if u.db:
            old.append(u.name + "-flyway")
            names.extend(old)
        auth = sorted({s.auth for s in supplies(u.id)})
        lines.append("| " + " | ".join([u.name, u.namespace, u.id, ", ".join(old), ", ".join(auth) or "없음",
                                        ", ".join(names) or "없음", ", ".join(blockers(u)) or "없음",
                                        "공급 보류" if not auth else "참조 전환 대기"]) + " |")
    lines += ["", "## KV v2와 소비 방식", "",
              "공급은 VSO 5분 주기 후보이며 재시작은 별도 승인한다. 해시의 필수 키는 아래 주소 전부다. "
              "DB URL과 공개 CA는 ConfigMap, DB 사용자명은 백엔드가 계산한다.", "",
              ", ".join(SENDERS), "",
              "| 배포 단위 | 백엔드 Secret | Vault 경로 | 필수 키 | 실제 소비 후보 | 갱신과 재시작 |",
              "|---|---|---|---|---|---|"]
    for uid in UNITS:
        for s in supplies(uid):
            how, refresh = {
                "hashes": ("읽기 전용 디렉터리", "재독 검증, 재시작 없음"),
                "app": ("개별 환경변수", "승인 후 순차 교체"),
                "external": ("개별 환경변수", "승인 후 순차 교체"),
                "flyway": ("전용 Job 환경변수", "다음 승인 Job만"),
            }[s.kind]
            keys = "주소 목록" if s.kind == "hashes" else ", ".join(s.keys)
            lines.append("| " + " | ".join([uid, s.name, MOUNT + "/" + s.path, keys, how, refresh]) + " |")
    for ns in NAMESPACES:
        lines.append(f"| {ns}/kafka-replay | kafka-replay | moduta/{replay(ns).path} "
                     "| Kafka 키 미정 | 전용 Job 보류 | 재실행 금지 |")
    lines += ["", "재전송 전용 인증 SA는 `vso-kafka-replay`, 실행 SA는 `kafka-replay`다. "
              "Outbox는 원래 업무 SA와 업무 Secret의 DB 암호만 재사용한다. "
              "notification 외부 경로, 관리자 웹, AI의 보류 사유는 [호환성 표](vault-compatibility.md)에 있다."]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("view", choices=["matrix", "kubernetes", "vault", "check", "activation"])
    mode = parser.parse_args().view
    if mode == "matrix":
        print(matrix(), end="")
        return
    data = bundle()
    validate(data)
    resources = data.pop("resources")
    if mode == "kubernetes":
        print("---\n".join(dump(r) for r in resources), end="")
    elif mode == "vault":
        print(json.dumps(data, indent=2, sort_keys=True))
    elif mode == "activation":
        for u in UNITS.values():
            if blockers(u):
                print(u.id, ", ".join(blockers(u)))
        parser.error("운영 전환 차단. 키 합의, RBAC 심사, GitOps 전환 승인과 실제 동기화 증빙 필요")
    else:
        print(f"Vault 후보 검증 완료. 역할 {len(data['roles'])}개, Kubernetes 리소스 {len(resources)}개. 운영 비활성")


if __name__ == "__main__":
    main()
