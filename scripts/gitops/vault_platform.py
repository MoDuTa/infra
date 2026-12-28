"""오프라인 Helm 렌더링과 VSO CRD 검증. 설치나 클러스터 조회는 하지 않는다."""

import argparse
import hashlib
import io
import os
import subprocess
import tarfile
import tempfile
from copy import deepcopy
from functools import lru_cache
from pathlib import Path

from jsonschema import Draft4Validator

from capacity import PLATFORM
from catalog import ROOT, dump, require
from manifests import documents, schemas, validate_documents
from policy import regular

DIRECTORY = ROOT / "kubernetes/vault/platform"
VSO = "vault-secrets-operator"
VSO_ACCOUNT = "vso-vault-secrets-operator-controller-manager"
GROUP = "secrets.hashicorp.com"
API = GROUP + "/v1beta1"
CHARTS = {
    "server": ("vault", "0.35.0", "2.2.2",
               "af113ee85a97e425dabd2c6a92f04cd46716a370c0dc4e66034d456647ada1de"),
    "operator": (VSO, "1.6.2", "1.6.2",
                 "0753310fc2d40f089fded7d1040e838994c8799ae7c59bd5f961ebf6361a1aa5"),
}
# v1.6.2의 manager가 등록하는 informer. CSI 드라이버는 사용하지 않는다.
WATCHED = ["vaultauths", "vaultauthglobals", "vaultconnections", "vaultdynamicsecrets",
           "vaultpkisecrets", "vaultstaticsecrets", "secrettransformations"]


def chart_dir():
    path = Path(os.environ["VAULT_CHART_DIR"]).resolve(strict=True)
    require(ROOT not in (path, *path.parents), "저장소 밖의 전용 임시 경로 필요")
    return path


def archive(component):
    name, version, _, digest = CHARTS[component]
    raw = regular(chart_dir() / f"{name}-{version}.tgz").read_bytes()
    require(hashlib.sha256(raw).hexdigest() == digest, f"{name} chart SHA-256 불일치")
    return raw


def close_schema(node):
    # CRD에서 알려지지 않은 필드가 API 서버에서 조용히 제거되기 전에 실패시킨다.
    if not isinstance(node, dict):
        return
    if "properties" in node and not node.get("x-kubernetes-preserve-unknown-fields"):
        node.setdefault("additionalProperties", False)
    for sub in node.get("properties", {}).values():
        close_schema(sub)
    for key in ("items", "additionalProperties"):
        close_schema(node.get(key))


@lru_cache(maxsize=1)
def definitions(raw):
    crds, validators = [], {}
    with tarfile.open(fileobj=io.BytesIO(raw)) as tgz:
        for item in tgz:
            if item.name.startswith(VSO + "/crds/") and item.name.endswith(".yaml"):
                require(item.isfile(), "VSO CRD 형식 오류")
                crds.extend(documents(tgz.extractfile(item).read().decode()))
    validate_documents(crds, schemas())
    require({x["spec"]["names"]["plural"] for x in crds} == {*WATCHED, "csisecrets"},
            "VSO CRD 구성 불일치")
    for crd in crds:
        spec = crd["spec"]
        kind = spec["names"]["kind"]
        require(spec["group"] == GROUP and spec["scope"] == "Namespaced", "VSO API 범위 불일치")
        if kind not in ("VaultConnection", "VaultAuth", "VaultStaticSecret"):
            continue
        version, = spec["versions"]
        require(version["name"] == "v1beta1" and version["served"] and version["storage"],
                "VSO CRD 버전 불일치")
        # 배포용 원본 CRD는 그대로 보존하고 로컬 검증용 사본만 엄격하게 검사한다.
        schema = deepcopy(version["schema"]["openAPIV3Schema"])
        close_schema(schema)
        validators[kind] = Draft4Validator(schema)
    require(len(validators) == 3, "VSO CRD 누락")
    return crds, validators


def validate_vso(resource: dict):
    _, validators = definitions(archive("operator"))
    require(isinstance(resource, dict) and set(resource) == {"apiVersion", "kind", "metadata", "spec"}
            and resource["apiVersion"] == API and isinstance(resource["kind"], str)
            and resource["kind"] in validators, "지원하지 않는 VSO 리소스")
    meta = resource["metadata"]
    require(isinstance(meta, dict) and set(meta) == {"name", "namespace"}
            and all(isinstance(v, str) and v for v in meta.values()), "VSO 식별자 오류")
    require(validators[resource["kind"]].is_valid(resource), "VSO CRD 검증 실패 " + resource["kind"])


def helm(component):
    name, version, app, _ = CHARTS[component]
    verified = archive(component)
    release = "vault" if component == "server" else "vso"
    binary = chart_dir() / "bin/helm"
    if binary.exists():
        regular(binary, exists=False)
    else:
        binary = "helm"
    with tempfile.TemporaryDirectory() as scratch:
        # Helm은 검사한 바이트 사본만 읽는다. 사용자 플러그인과 kubeconfig를 로드하지 않는다.
        env = dict(PATH=os.environ["PATH"], HOME=scratch, KUBECONFIG=os.devnull, HELM_NO_PLUGINS="1")

        def run(*args):
            return subprocess.check_output([binary, *args], env=env, text=True, timeout=60)

        require(run("version", "--template", "{{.Version}}").strip() == "v3.22.2", "Helm v3.22.2 필요")
        chart = Path(scratch) / f"{name}-{version}.tgz"
        chart.write_bytes(verified)
        values = Path(scratch) / "values.yaml"
        text = regular(DIRECTORY / f"{component}-values.yaml").read_text()
        documents(text)
        values.write_text(text)
        meta, = documents(run("show", "chart", chart))
        require((meta["name"], meta["version"], meta["appVersion"]) == (name, version, app),
                "chart 또는 앱 버전 불일치")
        args = [chart, "--namespace", name, "--kube-version", "1.36.1", "-f", values]
        run("lint", "--strict", *args)
        return documents(run("template", release, *args, "--no-hooks", "--skip-tests"))


def grant(name, sa, ns, rules, local=False):
    kind = "Role" if local else "ClusterRole"
    metadata = dict(name=name)
    if local:
        metadata["namespace"] = ns
    group = "rbac.authorization.k8s.io"
    return [dict(apiVersion=group + "/v1", kind=kind, metadata=metadata, rules=rules),
            dict(apiVersion=group + "/v1", kind=kind + "Binding", metadata=metadata,
                 roleRef=dict(apiGroup=group, kind=kind, name=name),
                 subjects=[dict(kind="ServiceAccount", name=sa, namespace=ns)])]


def rbac(component):
    if component == "server":
        return grant("moduta-vault-review", "vault", "vault", [
            dict(apiGroups=["authentication.k8s.io"], resources=["tokenreviews"], verbs=["create"])])
    # 전역은 읽기 전용이다. 업무별 쓰기와 TokenRequest는 업무 네임스페이스의 별도 Role이다.
    cluster = grant("moduta-vso-observe", VSO_ACCOUNT, VSO, [
        dict(apiGroups=[GROUP], resources=WATCHED, verbs=["get", "list", "watch"]),
        dict(apiGroups=[""], resources=["secrets", "serviceaccounts"], verbs=["list", "watch"])])
    # v1.6.2가 persistence=none에서도 시작할 때 자신이 쓰던 캐시를 정리한다.
    return cluster + grant("moduta-vso-local", VSO_ACCOUNT, VSO, [
        dict(apiGroups=[""], resources=["secrets"], verbs=["create", "deletecollection"]),
        dict(apiGroups=[""], resources=["secrets"], resourceNames=["vso-cc-storage-hmac-key"], verbs=["get"]),
        dict(apiGroups=["coordination.k8s.io"], resources=["leases"], verbs=["create"]),
        dict(apiGroups=["coordination.k8s.io"], resources=["leases"], verbs=["get", "update"],
             resourceNames=["b0d477c0.hashicorp.com"]),
        dict(apiGroups=[""], resources=["events"], verbs=["create", "patch"])], local=True)


def workload(objects, kind):
    obj, = [doc for doc in objects if doc["kind"] == kind]
    return obj["spec"]


def finalize(component, objects):
    if component == "server":
        # chart의 기본 exec probe는 CA 검증을 건너뛴다. CLI에 설정된 CA와 SNI를 적용한다.
        container, = workload(objects, "StatefulSet")["template"]["spec"]["containers"]
        require("readinessProbe" not in container, "기본 probe 비활성화 필요")
        container["readinessProbe"] = dict(exec={"command": ["vault", "status"]},
                                           periodSeconds=10, timeoutSeconds=5, failureThreshold=2)
    else:
        # v1.6.2의 선택 해제 불가능한 metrics proxy 및 Service를 제거한다.
        # manager의 metrics는 loopback으로만 남고 위임 인증 ClusterRole이 필요 없다.
        pod = workload(objects, "Deployment")["template"]["spec"]
        proxy, manager = pod["containers"]
        require(proxy["name"] == "kube-rbac-proxy" and manager["name"] == "manager", "VSO 컨테이너 변경")
        pod["containers"] = [manager]
        service, = [doc for doc in objects if doc["kind"] == "Service"]
        require(service["metadata"]["name"] == "vso-vault-secrets-operator-metrics-service",
                "예상하지 않은 VSO Service")
        objects.remove(service)
    return objects + rbac(component)


def validate_platform(component, objects):
    validate_documents(objects, schemas())
    server = component == "server"
    ns, _, tag, _ = CHARTS[component]
    base = ["ServiceAccount", "ConfigMap"]
    kinds = ["StatefulSet", "NetworkPolicy", "Service", "Service"] if server else ["Deployment"]
    resources = [x for x in objects if x["apiVersion"] != "rbac.authorization.k8s.io/v1"]
    require(sorted(x["kind"] for x in resources) == sorted(base + kinds)
            and all(x["metadata"].get("namespace") == ns for x in resources), "플랫폼 리소스 범위 초과")
    require([x for x in objects if x["apiVersion"] == "rbac.authorization.k8s.io/v1"] == rbac(component),
            "승인하지 않은 RBAC")
    spec = workload(objects, kinds[0])
    pod = spec["template"]["spec"]
    account = "vault" if server else VSO_ACCOUNT
    require(spec["replicas"] == 1 and pod["nodeSelector"] == {"moduta.io/role": "platform"}
            and not any(pod.get(k) for k in ("hostNetwork", "hostPID", "hostIPC", "tolerations", "initContainers"))
            and [x["metadata"]["name"] for x in resources if x["kind"] == "ServiceAccount"] == [account]
            and pod["serviceAccountName"] == account and pod["securityContext"]["runAsNonRoot"] is True,
            "플랫폼 배치 또는 계정 오류")
    container, = pod["containers"]
    size, = [s for name, _, s in PLATFORM if name == ns]
    require(container["image"] == f"hashicorp/{ns}:{tag}" and container["resources"] == size.resources()
            and container["securityContext"]["allowPrivilegeEscalation"] is False
            and not container["securityContext"].get("privileged") and not container.get("envFrom")
            and container["securityContext"]["capabilities"] == {"drop": ["ALL"]},
            "플랫폼 이미지, 용량 또는 권한 오류")
    if not server:
        args = container["args"]
        required = {"--client-cache-persistence-model=none", "--global-transformation-options=exclude-raw",
                    "--metrics-bind-address=127.0.0.1:8080", "--max-concurrent-reconciles=4"}
        require(spec["strategy"] == {"type": "Recreate"} and required <= set(args)
                and len({a.split("=")[0] for a in args}) == len(args)
                and not any("allow-default-globals" in arg for arg in args)
                and not any(x["name"].startswith("VSO_") for x in container["env"]),
                "VSO 전역 권한 또는 캐시 오류")
        return

    env = {x["name"]: x.get("value") for x in container["env"]}
    require(env.get("VAULT_CACERT") == "/vault/tls/ca.crt" and env.get("VAULT_TLS_SERVER_NAME") == "vault.vault.svc"
            and len(env) == len(container["env"]) and "VAULT_SKIP_VERIFY" not in env
            and env.get("VAULT_ADDR") == "https://127.0.0.1:8200"
            and container["readinessProbe"]["exec"]["command"] == ["vault", "status"], "인증서 검증 오류")
    volumes = {v["name"]: v for v in pod["volumes"]}
    mounts = {m["name"]: m for m in container["volumeMounts"]}
    require(set(volumes) == {"home", "config", "server-tls"}
            and volumes["server-tls"].get("secret") == {
                "secretName": "vault-server-tls", "defaultMode": 0o440,
                "items": [dict(key=k, path=k) for k in ("tls.key", "tls.crt", "ca.crt")]}
            and mounts.get("server-tls") == dict(name="server-tls", mountPath="/vault/tls", readOnly=True)
            and all(mounts.get(k, {}).get("mountPath") == "/vault/" + k for k in ("data", "audit")),
            "TLS 또는 영속 저장소 마운트 오류")
    config, = [x["data"]["extraconfig-from-values.hcl"] for x in objects if x["kind"] == "ConfigMap"]
    require(" ".join(config.split()) == (
        'ui = false disable_mlock = true listener "tcp" { address = "[::]:8200" cluster_address = "[::]:8201" '
        'tls_disable = 0 tls_min_version = "tls12" tls_cert_file = "/vault/tls/tls.crt" '
        'tls_key_file = "/vault/tls/tls.key" } storage "file" { path = "/vault/data" }'), "Vault HCL 변경")
    pvc = {claim["metadata"]["name"]: claim["spec"] for claim in spec["volumeClaimTemplates"]}
    require(set(pvc) == {"data", "audit"} and all(
        v["storageClassName"] == "vault-encrypted-gp3" and v["accessModes"] == ["ReadWriteOnce"]
        and v["resources"]["requests"]["storage"] == "5Gi" for v in pvc.values())
        and spec["persistentVolumeClaimRetentionPolicy"] == {"whenDeleted": "Retain", "whenScaled": "Retain"},
        "Vault 영속 저장소 오류")
    services = [x["spec"] for x in objects if x["kind"] == "Service"]
    require(all(s.get("type", "ClusterIP") == "ClusterIP" and not s.get("externalIPs") for s in services),
            "Vault 외부 노출 금지")
    ingress = workload(objects, "NetworkPolicy")["ingress"]
    require(ingress == [{"from": [{
        "namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": VSO}},
        "podSelector": {"matchLabels": {"app.kubernetes.io/instance": "vso", "control-plane": "controller-manager"}}
    }], "ports": [{"port": 8200, "protocol": "TCP"}]}], "Vault 수신 범위 오류")


def render(component):
    if component == "crds":
        return definitions(archive("operator"))[0]
    result = finalize(component, helm(component))
    validate_platform(component, result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--render", choices=["crds", *CHARTS], help="로컬 검토용 YAML 출력")
    args = parser.parse_args()
    if args.render:
        print("---\n".join(dump(x) for x in render(args.render)), end="")
    else:
        for component in ("crds", *CHARTS):
            print(component, len(render(component)), "개 리소스 검증 완료")
