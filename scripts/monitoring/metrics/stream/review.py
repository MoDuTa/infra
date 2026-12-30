"""Additional offline review files. No credentials, external delivery or Kafka egress."""
import json
import re
import sys
from pathlib import Path
import yaml

from bundle import NS, PROM, KSM, BACKENDS, obj, files, label, peer, dump, require, write
from capacity import OBSERVER, ALERTMANAGER
from stream.collector import routes
from stream.policy import AM, prometheus, rules
from stream.routing import routing

PORTS = {"observer": 9404, "alertmanager": 9093}


def components(name, image):
    observer = name == "observer"
    port = PORTS[name]
    policy = obj("networking.k8s.io/v1", "NetworkPolicy", name,
                 spec=dict(podSelector=dict(matchLabels=label(name)), policyTypes=["Ingress", "Egress"],
                           ingress=[{"from": [peer(NS, label(PROM))], "ports": [dict(protocol="TCP", port=port)]}],
                           egress=[]))
    policy["metadata"]["annotations"] = {"argocd.argoproj.io/sync-wave": "-2"}
    yield policy
    yield obj("v1", "ServiceAccount", name, automountServiceAccountToken=False)
    yield obj("v1", "Service", name, spec=dict(type="ClusterIP", selector=label(name),
              ports=[dict(port=port, targetPort=port, protocol="TCP")]))

    def probe(path, retries):
        return dict(httpGet=dict(path=path, port=port), periodSeconds=10, timeoutSeconds=3,
                    failureThreshold=retries)

    ready = "/health" if observer else "/-/ready"
    container = dict(name=name, image=image, resources=(OBSERVER if observer else ALERTMANAGER).resources(),
                     ports=[dict(name="http", containerPort=port)], startupProbe=probe(ready, 30),
                     readinessProbe=probe(ready, 3), livenessProbe=probe("/health" if observer else "/-/healthy", 5),
                     securityContext=dict(readOnlyRootFilesystem=True, allowPrivilegeEscalation=False,
                                          capabilities=dict(drop=["ALL"])),
                     volumeMounts=[dict(name="config", mountPath="/etc/stream", readOnly=True)])
    volumes = [dict(name="config", configMap=dict(name=name+"-config"))]
    if observer:
        volumes.append(dict(name="auth", secret=dict(secretName="observer-runtime", defaultMode=288,
                            items=[dict(key="client.json", path="client.json")])))
        container["volumeMounts"].append(dict(name="auth", mountPath="/run/kafka", readOnly=True))
    else:
        container["args"] = ["--config.file=/etc/stream/alert.yml", "--cluster.listen-address=",
                             "--storage.path=/alertmanager", "--data.retention=24h"]
        volumes.append(dict(name="data", emptyDir=dict(sizeLimit="128Mi")))
        container["volumeMounts"].append(dict(name="data", mountPath="/alertmanager"))
    pod = dict(containers=[container], serviceAccountName=name, automountServiceAccountToken=False,
               enableServiceLinks=False, nodeSelector={"moduta.io/role": "platform"}, volumes=volumes,
               securityContext=dict(runAsNonRoot=True, runAsUser=65534, runAsGroup=65534, fsGroup=65534,
                                    seccompProfile=dict(type="RuntimeDefault")))
    yield obj("apps/v1", "Deployment", name, spec=dict(replicas=1, strategy=dict(type="Recreate"),
              selector=dict(matchLabels=label(name)), template=dict(metadata=dict(labels=label(name)), spec=pod)))


def candidate(api_ips, nodes, inventory, expected, image):
    require(re.fullmatch(r"[a-z0-9.-]+/[a-z0-9/-]+@sha256:[0-9a-f]{64}", image), "pin observer digest")
    require(nodes and api_ips and expected, "empty targets")
    approved = {(ns, service) for ns, service, enabled in expected if type(enabled) is bool}
    require(len(approved) == len(expected) and approved <= set(BACKENDS), "invalid service approval")
    for ns, service, *_ in inventory:
        require((ns, service) in approved, "consumer outside review")
    result = files(api_ips, nodes)
    cfg = prometheus(routes(inventory), nodes)
    # No additional API discovery grants. Backend job remains disconnected until path protection.
    pairs = "|".join(f"{n};{s};{s}" for n, s in sorted(approved))
    cfg["scrape_configs"][2]["relabel_configs"][2]["regex"] = pairs
    result.update({"prometheus.yml": dump(cfg), "rules.yml": dump(rules(expected)),
                   "routes.json": json.dumps(inventory, sort_keys=True)+"\n", "alert.yml": dump(routing())})
    prom = list(yaml.safe_load_all(result[PROM+".yaml"]))
    net = prom[0]["spec"]
    net["egress"] = [e for e in net["egress"] if e["ports"][0]["port"] != 8080 or
                     e["to"] == [peer(NS, label(KSM))]]
    k = yaml.safe_load(result["kustomization.yaml"])
    for name, port in PORTS.items():
        net["egress"].append(dict(to=[peer(NS, label(name))], ports=[dict(port=port, protocol="TCP")]))
        k["resources"].append(name+".yaml")
        k["configMapGenerator"].append(dict(name=name+"-config",
                                            files=["routes.json" if name == "observer" else "alert.yml"]))
        result[name+".yaml"] = "---\n".join(map(dump, components(name, image if name == "observer" else AM)))
    ksm = list(yaml.safe_load_all(result[KSM+".yaml"]))
    ksm[-1]["spec"]["template"]["spec"]["containers"][0]["args"][-1] += ",kube_pod_container_status_last_terminated_reason"
    result[KSM+".yaml"] = "---\n".join(map(dump, ksm))
    result["kustomization.yaml"] = dump(k)
    result[PROM+".yaml"] = "---\n".join(map(dump, prom))
    return result


def delivery_contract():
    """Review fragment only. Not part of either Kustomization."""
    return dict(volume=dict(name="notify", secret=dict(secretName="alertmanager-receivers", defaultMode=288,
                items=[dict(key=t+"-"+s, path=t+"-"+s) for t in ("infra", "backend")
                       for s in ("warning", "critical")])),
                mount=dict(name="notify", mountPath="/run/notify", readOnly=True),
                config=routing(external_review=True))


if __name__ == "__main__":
    if sys.argv[1:] == ["--delivery-contract"]:
        print(dump(delivery_contract()))
    else:
        inputs, destination = map(Path, sys.argv[1:])
        data = candidate(**json.loads(inputs.read_text()))
        destination.mkdir(mode=0o700)
        write(destination, data)
