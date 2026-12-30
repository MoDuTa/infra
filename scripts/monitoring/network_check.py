"""Render temporary connectivity fixtures offline. Does not contact a cluster.

After separate approval the printed test program can run on stdin in the
selected probe container. Its trace and region come from the reviewed fixture.
"""
import argparse
import json
import re

NAMESPACES = {"central": "central", "region-001": "seoul", "region-002": "daejeon"}
PYTHON = "python:3.13-slim@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f"
LABEL = "moduta.io/zipkin-check"

PROGRAM = '''
import http.client, json, os, secrets, socket, time
from contextlib import closing
host = "zipkin.monitoring.svc.cluster.local"
region = os.environ["CHECK_REGION"]
service = "synthetic-" + region
print("DNS", socket.gethostbyname(host))
def unreachable(port):
    try:
        with socket.create_connection((host, port), timeout=4):
            raise SystemExit("unexpected TCP success")
    except (TimeoutError, ConnectionRefusedError):
        print("TCP unavailable", port, "verify policy logs separately")
unreachable(9412)
if os.environ["CHECK_MODE"] == "denied":
    unreachable(9411)
    raise SystemExit(0)
def call(method, path, body=None):
    with closing(http.client.HTTPConnection(host, 9411, timeout=5)) as conn:
        conn.request(method, path, body, {"Content-Type": "application/json"})
        response = conn.getresponse()
        raw = response.read(65537)
        if response.status != (202 if body else 200) or len(raw) > 65536:
            raise SystemExit("status or size")
        return None if body else json.loads(raw)
if call("GET", "/health").get("status") != "UP":
    raise SystemExit("unhealthy")
trace, span = secrets.token_hex(16), secrets.token_hex(8)
item = dict(traceId=trace, id=span, name="synthetic", kind="SERVER",
            localEndpoint=dict(serviceName=service), timestamp=time.time_ns()//1000, duration=1)
call("POST", "/api/v2/spans", json.dumps([item]))
print("SYNTHETIC", region, trace, span)
time.sleep(3)
if call("GET", "/api/v2/trace/" + trace) != [item]:
    raise SystemExit("synthetic trace mismatch")
print("verified")
'''


def fixtures(namespace, run):
    if namespace not in NAMESPACES or not re.fullmatch("[a-f0-9]{12}", run):
        raise ValueError("check namespace and new run id")
    name = "zipkin-check-" + run
    for mode in ("denied", "allowed"):
        labels = {LABEL: run + "-" + mode}
        container = dict(name="check", image=PYTHON, command=["python", "-B", "-c", "import time; time.sleep(900)"],
                         env=[dict(name="CHECK_REGION", value=namespace), dict(name="CHECK_MODE", value=mode)],
                         securityContext=dict(readOnlyRootFilesystem=True, allowPrivilegeEscalation=False,
                                              capabilities=dict(drop=["ALL"])),
                         resources=dict(requests=dict(cpu="10m", memory="32Mi"),
                                        limits=dict(cpu="100m", memory="64Mi")))
        pod = dict(automountServiceAccountToken=False, enableServiceLinks=False, containers=[container],
                   nodeSelector={"moduta.io/role": NAMESPACES[namespace]},
                   securityContext=dict(runAsNonRoot=True, runAsUser=65534, seccompProfile=dict(type="RuntimeDefault")))
        yield dict(apiVersion="apps/v1", kind="Deployment",
                   metadata=dict(name=name + "-" + mode, namespace=namespace),
                   spec=dict(replicas=1, selector=dict(matchLabels=labels),
                             template=dict(metadata=dict(labels=labels), spec=pod)))
    peer = dict(namespaceSelector=dict(matchLabels={"kubernetes.io/metadata.name": namespace}),
                podSelector=dict(matchLabels={LABEL: run + "-allowed"}))
    yield dict(apiVersion="networking.k8s.io/v1", kind="NetworkPolicy",
               metadata=dict(name=name, namespace="monitoring"),
               spec=dict(podSelector=dict(matchLabels={"app.kubernetes.io/name": "zipkin"}),
                         policyTypes=["Ingress"], ingress=[{"from": [peer], "ports": [{"protocol": "TCP", "port": 9411}]}]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("namespace", choices=NAMESPACES)
    parser.add_argument("run", help="12 unique lower-case hex digits per namespace")
    parser.add_argument("--program", action="store_true")
    args = parser.parse_args()
    docs = list(fixtures(args.namespace, args.run))
    print(PROGRAM if args.program else json.dumps(dict(apiVersion="v1", kind="List", items=docs), indent=2))
