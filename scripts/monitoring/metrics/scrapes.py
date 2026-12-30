"""Reviewed metrics contracts. Cluster jobs are opt-in review output only."""
import re

from catalog import UNITS
from boards import UID

REGIONS = {"central": "central", "region-001": "001", "region-002": "002", "monitoring": "platform"}
BACKENDS = [(u.namespace, u.name) for u in UNITS.values() if u.key != "admin-web"]
STATE_METRICS = [
    "kube_node_status_condition", "kube_node_status_allocatable",
    "kube_pod_status_ready", "kube_pod_container_status_restarts_total",
    "kube_pod_container_resource_requests", "kube_pod_container_resource_limits",
    "kube_deployment_spec_replicas", "kube_deployment_status_replicas",
    "kube_deployment_status_replicas_available"]
TOKEN = "/var/run/secrets/kubernetes.io/serviceaccount/"
GC_NAMES = "jvm_gc_pause_seconds_(count|sum)"
OTHER_NAMES = ("http_server_requests_seconds_(count|sum|bucket)|jvm_memory_used_bytes|"
               "jvm_threads_live_threads|process_start_time_seconds|hikaricp_connections_(active|pending)")
BACKEND_NAMES = OTHER_NAMES+"|"+GC_NAMES
# Anchored RE2 alternatives for reviewed HotSpot 21 pause notifications.
GC_LABELS = {
    "gc": "G1 (Young|Old) Generation|Copy|MarkSweepCompact|PS Scavenge|PS MarkSweep",
    "action": "end of (minor|major) GC",
    "cause": (r"G1 Evacuation Pause|G1 Humongous Allocation|G1 Compaction Pause|G1 Preventive Collection|"
              r"Allocation Failure|Metadata GC Threshold|Metadata GC Clear Soft References|System\.gc\(\)|"
              r"GCLocker Initiated GC|Ergonomics|Heap Inspection Initiated GC|Heap Dump Initiated GC"),
}
USAGE = "(container|node)_(cpu_usage_seconds_total|memory_working_set_bytes)"
COMMON = "__name__|instance|job|environment|namespace|region|service|pod"


def keep(source, regex):
    return dict(action="keep", source_labels=source.split(";"), regex=regex)


def replace(source, label, regex="(.+)", value="$1"):
    return dict(action="replace", source_labels=source.split(";"), target_label=label,
                regex=regex, replacement=value)


def restrict(labels):
    return dict(action="labelkeep", regex=COMMON+"|"+labels)


def location():
    return [replace("namespace", "region", ns, region) for ns, region in REGIONS.items()]


def local(name, port, names):
    host = "localhost" if name == "prometheus" else name
    return dict(job_name=name, static_configs=[dict(targets=[f"{host}:{port}"],
                labels=dict(namespace="monitoring", service=name, region="platform"))],
                metric_relabel_configs=[keep("__name__", names), restrict("version|revision|branch")])


def zipkin_review():
    # Not appended to either profile. Both sides of 9411 require separate review.
    job = local("zipkin", 9411, "zipkin_collector_(spans|messages)(_dropped)?_total|zipkin_collector_bytes_total")
    job.update(metrics_path="/prometheus", follow_redirects=False,
               relabel_configs=[dict(target_label="environment", replacement="demo")])
    job["metric_relabel_configs"][-1] = restrict("transport")
    return job


OUTBOX = "moduta_outbox_(pending|oldest_pending_seconds|failed_total)"
MOVED = "moduta_event_moved_total"


def backend(destinations=()):
    # Each scrape is a ready, non-init HTTP container. Never use a load-balanced Service.
    pairs = "|".join(f"{ns};{svc};{svc}" for ns, svc in BACKENDS)
    meta = "__meta_kubernetes_"
    def pod(key):
        return meta+"pod_"+key
    selectors = [keep(pod("phase")+";"+pod("ready")+";"+pod("container_init"), "Running;true;false"),
                 keep(pod("container_port_name")+";"+pod("container_port_number")+";"+
                      pod("container_port_protocol"), "http;8080;TCP"),
                 keep(meta+"namespace;"+pod("label_app_kubernetes_io_name")+";"+pod("container_name"), pairs),
                 replace(meta+"namespace", "namespace"), replace(pod("name"), "pod"),
                 replace(pod("container_name"), "service"), *location()]
    # Only explicitly reviewed, bounded routes and dimensions. Never collapse unknown paths.
    filters = [keep("__name__", BACKEND_NAMES), keep("status", "|[1-5][0-9][0-9]|UNKNOWN"),
               keep("method", "|GET|HEAD|POST|PUT|PATCH|DELETE|OPTIONS"),
               keep("uri", r"|/|/api/rentals|/api/stations|/station|/station/stations/\{stationId\}|"
                    r"/me/rental/rides|/me/payment/payments|/account/signups|/me/mileage|/central/bike/bikes|"
                    r"/me/report/reports|/admin/station/stations|NOT_FOUND|UNKNOWN|root"),
               keep("area", "|heap|nonheap"), keep("id", "|G1 Eden Space|G1 Old Gen|G1 Survivor Space|Metaspace|Compressed Class Space|CodeHeap '(non-nmethods|profiled nmethods|non-profiled nmethods)'"),
               keep("exception", "|none|None|UNKNOWN"), keep("error", "|none|None|UNKNOWN"),
               keep("pool", "|HikariPool-[1-9]"), keep("le", "|[0-9.]{1,16}|[+]Inf")]
    # Drop these dimensions from other metrics. For GC, retain missing dimensions
    # as absent, and reject unreviewed samples instead of merging their identities.
    for label, allowed in GC_LABELS.items():
        filters.extend([replace("__name__", label, OTHER_NAMES, ""), keep(label, "|"+allowed)])
    labels = "method|status|uri|area|id|pool|le|gc|action|cause"
    if destinations:
        # Reject unknown destinations before labelkeep, not after different series collapse.
        filters[0] = keep("__name__", "|".join([BACKEND_NAMES, OUTBOX, MOVED]))
        pairs = "|".join(("dlt" if t.endswith(".dlt") else "retry")+";"+re.escape(t)
                         for t in sorted(set(destinations)))
        filters.extend([keep("__name__;to;topic", f"({BACKEND_NAMES}|{OUTBOX});;|{MOVED};({pairs})"),
                        keep("__name__;gc;action;cause", f"({BACKEND_NAMES});.*|({OUTBOX}|{MOVED});;;")])
        labels += "|topic|to"
    filters.append(restrict(labels))
    return dict(job_name="backend", metrics_path="/actuator/prometheus", target_limit=78,
                kubernetes_sd_configs=[dict(role="pod", namespaces=dict(names=list(REGIONS)[:3]))],
                relabel_configs=selectors, metric_relabel_configs=filters)


def config(nodes=None):
    jobs = [local("prometheus", 9090, "prometheus_tsdb_(head_series|storage_blocks_bytes)|process_resident_memory_bytes"),
            local("grafana", 3000, "process_resident_memory_bytes|process_start_time_seconds")]
    if nodes:
        resource = [keep("__name__", USAGE), keep("namespace", "|" + "|".join(REGIONS)),
                    replace("container", "service"), *location(), restrict("node|container")]
        jobs.extend([backend(), dict(job_name="state", static_configs=[dict(targets=["kube-state-metrics:8080"])],
                     metric_relabel_configs=[keep("__name__", "|".join(STATE_METRICS)), *location(),
                                             replace("container", "service"), replace("deployment", "service"),
                                             restrict("container|condition|status|resource|unit|node|deployment")]),
                     dict(job_name="resource", scheme="https", metrics_path="/metrics/resource",
                          authorization=dict(credentials_file=TOKEN+"token"), tls_config=dict(ca_file=TOKEN+"ca.crt"),
                          static_configs=[dict(targets=[ip+":10250"], labels=dict(node=name))
                                          for name, ip in sorted(nodes.items())],
                          metric_relabel_configs=resource)])
    for job in jobs:
        job.update(follow_redirects=False, honor_labels=False)
        job.setdefault("relabel_configs", []).append(dict(target_label="environment", replacement="demo"))
    return {"global": dict(scrape_interval="30s", scrape_timeout="8s", evaluation_interval="30s",
                           sample_limit=5000, target_limit=12, label_limit=32, label_value_length_limit=128,
                           body_size_limit="8MB"),
            "rule_files": ["/etc/prometheus/rules.yml"], "scrape_configs": jobs}


RULES = dict(groups=[dict(name="availability", rules=[
    dict(record="moduta:scrape_failed:count", expr="sum by (environment, job) (1 - up)"),
    dict(record="moduta:scrape_seen:count", expr="count by (environment, job) (up)")])])
DATASOURCE = dict(apiVersion=1, datasources=[
    dict(name="MoDuTa", uid=UID, type="prometheus", access="proxy", url="http://prometheus:9090",
         isDefault=True, editable=False, jsonData=dict(timeInterval="30s", httpMethod="POST"))])
PROVIDER = dict(apiVersion=1, providers=[
    dict(name="moduta", folder="MoDuTa", type="file", disableDeletion=False, allowUiUpdates=False,
         updateIntervalSeconds=30, options=dict(path="/etc/moduta"))])
