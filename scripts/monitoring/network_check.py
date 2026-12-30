"""Render temporary connectivity fixtures offline. Does not contact a cluster.

After separate approval the printed test program can run on stdin in the
selected probe container. Its trace and region come from the reviewed fixture.
"""
import argparse
import json
import re

if __package__:
    from .settings import NAME, NAMESPACES, SCOPE
else:
    from settings import NAME, NAMESPACES, SCOPE

PYTHON = "python:3.13-slim@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f"
LABEL = "moduta.io/zipkin-check"

PROGRAM = '''
import http.client, json, os, socket
from contextlib import closing

host = "zipkin.monitoring.svc.cluster.local"

def unique(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError
    return dict(pairs)

def invalid(_):
    raise ValueError

def unreachable(port):
    try:
        with socket.create_connection((host, port), timeout=4):
            raise SystemExit("unexpected TCP success")
    except (TimeoutError, ConnectionRefusedError):
        print("TCP unavailable", port, "verify policy logs separately")

def call(method, path, body=None):
    try:
        with closing(http.client.HTTPConnection(host, 9411, timeout=5)) as conn:
            conn.request(method, path, body, {"Content-Type": "application/json"})
            response = conn.getresponse()
            length = response.getheader("Content-Length")
            raw = response.read(65537)
            if response.status != (202 if body is not None else 200) or len(raw) > 65536:
                raise SystemExit("status or size")
            if length is not None and (not length.isascii() or not length.isdigit() or int(length) != len(raw)):
                raise SystemExit("invalid size")
            if method == "GET":
                return json.loads(raw.decode("utf8"), object_pairs_hook=unique, parse_constant=invalid)
    except (OSError, http.client.HTTPException, ValueError, RecursionError):
        raise SystemExit("request or JSON failed")

try:
    socket.gethostbyname(host)
    print("DNS OK")
    unreachable(9412)
    if os.environ["CHECK_MODE"] == "denied":
        unreachable(9411)
        raise SystemExit(0)
    if os.environ["CHECK_MODE"] != "allowed":
        raise SystemExit("invalid mode")
except OSError:
    raise SystemExit("DNS or control failed")
health = call("GET", "/health")
if not isinstance(health, dict) or health.get("status") != "UP":
    raise SystemExit("unhealthy")
print("TCP 9411 HTTP 200 UP")
'''


def synthetic_program():
    return PROGRAM + '''
import secrets, time
region = os.environ["CHECK_REGION"]
trace, span = secrets.token_hex(16), secrets.token_hex(8)
item = dict(traceId=trace, id=span, name="synthetic", kind="SERVER",
            localEndpoint=dict(serviceName="synthetic-" + region), tags={"moduta.region": region},
            timestamp=time.time_ns()//1000, duration=1)
call("POST", "/api/v2/spans", json.dumps([item]))
time.sleep(3)
if call("GET", "/api/v2/trace/" + trace) != [item]:
    raise SystemExit("synthetic trace mismatch")
print("synthetic round trip verified")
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
    match = {NAME: namespace}
    if namespace != "central":
        match[SCOPE] = "region"
    peer = dict(namespaceSelector=dict(matchLabels=match),
                podSelector=dict(matchLabels={LABEL: run + "-allowed"}))
    yield dict(apiVersion="networking.k8s.io/v1", kind="NetworkPolicy",
               metadata=dict(name=name, namespace="monitoring"),
               spec=dict(podSelector=dict(matchLabels={"app.kubernetes.io/name": "zipkin"}),
                         policyTypes=["Ingress"], ingress=[{"from": [peer], "ports": [{"protocol": "TCP", "port": 9411}]}]))


def cleanup_targets(namespace, run):
    # Inventory for manual UID comparison only. Remove the extra grant first.
    return [(d["kind"], d["metadata"]["namespace"], d["metadata"]["name"])
            for d in reversed(list(fixtures(namespace, run)))]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("namespace", choices=NAMESPACES)
    parser.add_argument("run", help="12 unique lower-case hex digits per namespace")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--program", action="store_true", help="health only")
    mode.add_argument("--synthetic-program", action="store_true", help="health plus synthetic round trip")
    mode.add_argument("--cleanup-targets", action="store_true", help="print names only")
    args = parser.parse_args()
    docs = list(fixtures(args.namespace, args.run))
    if args.cleanup_targets:
        print(json.dumps(cleanup_targets(args.namespace, args.run)))
    elif args.program or args.synthetic_program:
        print(synthetic_program() if args.synthetic_program else PROGRAM)
    else:
        print(json.dumps(dict(apiVersion="v1", kind="List", items=docs), indent=2))
