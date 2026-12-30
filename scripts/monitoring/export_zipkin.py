"""Export only approved Zipkin v2 fields from a local collector, with no proxy or redirects."""
import argparse
import hashlib
import http.client
import ipaddress
import json
import os
import re
import signal
import stat
import sys
import tempfile
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode

from settings import CENTRAL, NAMESPACES, REGIONAL

KST = timezone(timedelta(hours=9))
MAX_BYTES = 2 * 1024 * 1024
MAX_TRACES = 100
TIMEOUT = 8
SERVICES = CENTRAL | REGIONAL | {"kafka"}
OPERATIONS = set("get post put patch delete head http send receive publish process retry synthetic checkout".split())
TAGS = {"error": {"", "true", "false"}, "http.method": {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"},
        "messaging.system": {"kafka"}, "moduta.region": NAMESPACES}


class Refuse(Exception):
    """Only constant reason codes may leave the process."""


def check(ok, code="invalid-response"):
    if not ok:
        raise Refuse(code)


def hex_id(value, sizes):
    return (isinstance(value, str) and len(value) in sizes and re.fullmatch("[0-9a-f]+", value)
            and int(value, 16) != 0)


def approved_service(name):
    return isinstance(name, str) and (name in SERVICES or
            (name.startswith("synthetic-") and name.removeprefix("synthetic-") in NAMESPACES))


def scope(service, tags):
    if "moduta.region" not in tags:
        return "unknown"
    region = tags["moduta.region"]
    if service.startswith("synthetic-"):
        check(service == "synthetic-" + region, "scope-mismatch")
    elif service != "kafka":
        check(service in (CENTRAL if region == "central" else REGIONAL), "scope-mismatch")
    return region


def query(trace=None, start=None, end=None, service=None, limit=50):
    check(type(limit) is int and 1 <= limit <= MAX_TRACES, "invalid-limit")
    if trace is not None:
        check(hex_id(trace, (16, 32)), "invalid-trace-id")
        check(start is end is service is None, "mixed-query")
        return "/api/v2/trace/" + trace, {"traceId": trace}
    check(type(start) is type(end) is int and 0 < start < end < 10**13 and end - start <= 86400000,
          "invalid-window")
    params = dict(endTs=end, lookback=end-start, limit=limit)
    if service is not None:
        check(approved_service(service), "invalid-service")
        params["serviceName"] = service
    return "/api/v2/traces?" + urlencode(params), params


def unique(pairs):
    result = dict(pairs)
    check(len(result) == len(pairs), "invalid-json")
    return result


def timeout(*_):
    raise TimeoutError


def fetch(url, path):
    match = re.fullmatch(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})", url)
    check(match and int(match[1]) <= 65535, "loopback-only")
    conn = http.client.HTTPConnection("127.0.0.1", int(match[1]), timeout=TIMEOUT)
    try:
        conn.request("GET", path, headers={"Accept": "application/json", "Connection": "close"})
        with conn.getresponse() as res:
            if res.status == 404 and path.startswith("/api/v2/trace/"):
                return []
            check(not 300 <= res.status < 400, "redirect")
            check(res.status == 200, "http-error")
            check(res.headers.get_content_type() == "application/json" and not res.getheader("Content-Encoding"))
            size = res.getheader("Content-Length")
            if size is not None:
                check(size.isascii() and size.isdigit() and len(size) <= 10 and not res.chunked)
                check(int(size) <= MAX_BYTES, "too-large")
            raw = res.read(MAX_BYTES + 1)
            check(len(raw) <= MAX_BYTES, "too-large")
            check(size is None or len(raw) == int(size), "truncated")
        return json.loads(raw.decode("utf-8"), object_pairs_hook=unique,
                          parse_constant=lambda _: check(False, "invalid-json"))
    except (TimeoutError,):
        raise Refuse("timeout") from None
    except (OSError, http.client.HTTPException):
        raise Refuse("connection") from None
    except (ValueError, RecursionError):
        raise Refuse("invalid-json") from None
    finally:
        conn.close()


def endpoint(value, local):
    check(type(value) is dict and value.keys() <= {"serviceName", "ipv4", "ipv6", "port"}, "unsafe-endpoint")
    name = value.get("serviceName")
    check((not local and "serviceName" not in value) or approved_service(name), "unsafe-service")
    for key in ("ipv4", "ipv6"):
        if key in value:
            try:
                addr = value[key]
                check(type(addr) is str and "%" not in addr and ipaddress.ip_address(addr).version == int(key[-1]))
            except ValueError:
                raise Refuse("unsafe-endpoint") from None
    if "port" in value:
        check(type(value["port"]) is int and 0 < value["port"] < 65536)
    return name  # Never persist network addresses.


def sanitize(span):
    required = {"traceId", "id", "timestamp", "duration", "localEndpoint", "name"}
    permitted = required | {"kind", "parentId", "remoteEndpoint", "tags", "shared", "debug"}
    check(type(span) is dict and required <= span.keys(), "missing-field")
    check(span.keys() <= permitted, "unsafe-field")
    check(hex_id(span["traceId"], (16, 32)) and hex_id(span["id"], (16,)))
    if "parentId" in span:
        check(hex_id(span["parentId"], (16,)) and span["parentId"] != span["id"])
    for field in ("duration", "timestamp"):
        check(type(span[field]) is int and 0 < span[field] < 2**63)
    check(type(span["name"]) is str and span["name"] in OPERATIONS, "unsafe-operation")
    kind = span.get("kind", "LOCAL")
    check(kind in ("CLIENT", "SERVER", "PRODUCER", "CONSUMER", "LOCAL"))
    check(type(span.get("shared", False)) is bool and type(span.get("debug", False)) is bool)
    tags = span.get("tags", {})
    check(type(tags) is dict)
    for key, value in tags.items():
        check(type(value) is str and ((key in TAGS and value in TAGS[key]) or
              (key == "http.status_code" and re.fullmatch("[1-5][0-9]{2}", value))), "unsafe-tag")
    service = endpoint(span["localEndpoint"], True)
    remote = endpoint(span["remoteEndpoint"], False) if "remoteEndpoint" in span else None
    error = tags.get("error", "false") != "false" or int(tags.get("http.status_code", "200")) >= 500
    return dict(traceId=span["traceId"], spanId=span["id"], parentId=span.get("parentId"),
                timestampUs=span["timestamp"], durationUs=span["duration"], kind=kind, service=service,
                remote=remote, region=scope(service, tags), error=error,
                shared=span.get("shared", False))


def normalize(data, params, sampling):
    check(type(data) is list)
    check(data, "sampled-no-result" if sampling < 100 else "no-result")
    direct = "traceId" in params
    rows = [data] if direct else data
    check(direct or len(rows) <= params["limit"], "over-limit")
    traces, seen = [], set()
    for row in rows:
        check(type(row) is list and 0 < len(row) <= 2000, "invalid-trace")
        spans = [sanitize(s) for s in row]
        tid = spans[0]["traceId"]
        check(all(s["traceId"] == tid for s in spans) and tid not in seen, "mixed-traces")
        seen.add(tid)
        if direct:
            check(tid == params["traceId"], "wrong-trace")
        else:
            check(any(params["endTs"] - params["lookback"] <= s["timestampUs"] // 1000 <= params["endTs"]
                      and s["service"] == params.get("serviceName", s["service"]) for s in spans), "wrong-window")
        groups = defaultdict(list)
        for span in spans:
            groups[span["spanId"]].append(span)
        for pair in groups.values():
            if len(pair) == 1:
                check(not pair[0]["shared"], "incomplete-shared")
            else:
                check(len(pair) == 2 and {(s["kind"], s["shared"]) for s in pair} ==
                      {("CLIENT", False), ("SERVER", True)} and pair[0]["parentId"] == pair[1]["parentId"],
                      "duplicate-span")
                pair.sort(key=lambda s: s["shared"])
        check(sum(p[0]["parentId"] is None for p in groups.values()) == 1, "incomplete-root")
        visited = set()
        for sid in groups:
            chain = set()
            while sid is not None and sid not in visited:
                check(sid in groups and sid not in chain, "incomplete-parent")
                chain.add(sid)
                sid = groups[sid][0]["parentId"]
            visited.update(chain)
        for s in spans:
            parent = s["parentId"]
            s["parentService"] = (groups[s["spanId"]][0]["service"] if s["shared"] else
                                  groups[parent][-1]["service"] if parent else None)
        traces.append(spans)
    return traces, not direct and len(rows) == params["limit"]


def aggregate(traces, meta):
    # Only closed categories and counters can enter the review copy.
    condition = meta["test"].split("-")[0]
    lines = [f"# {condition} · 샘플링 {meta['samplingPercent']}%", "",
             f"판정 {meta['status']} · 누락 {meta['missing']} · 전체성 미확인",
             "처리 시간은 span 합계이며 중첩 구간을 포함한다. 전체 업무 건수는 별도 로그와 대조한다.", "",
             "| 서비스 | 지역 | span 수 | 합계(µs) | 오류 표시 |", "|---|---|---:|---:|---:|"]
    totals = defaultdict(list)
    for trace in traces:
        for s in trace:
            totals[s["service"], s["region"]].append(s)
    for (service, region), spans in sorted(totals.items()):
        lines.append(f"| {service} | {region} | {len(spans)} | {sum(s['durationUs'] for s in spans)} "
                     f"| {sum(s['error'] for s in spans)} |")
    return "\n".join(lines) + "\n"


def summary(traces, meta):
    lines = [f"# 내부 대조 {meta['test']} · {meta['collectedKST']} KST · 추적 {len(traces)}건", "",
             aggregate(traces, meta)]
    for trace in traces:
        lines.extend(["", "## " + trace[0]["traceId"], ""])
        for s in sorted(trace, key=lambda x: x["timestampUs"]):
            lines.append(f"- {s['parentService'] or 'root'} → {s['service']} ({s['region']}, {s['kind']}) "
                         f"{s['spanId']} · {s['durationUs']} µs" + (" · 오류" if s["error"] else ""))
    return "\n".join(lines) + "\n"


def save(parent, traces, meta):
    parent = Path(parent)
    check(parent.is_absolute() and parent.resolve(strict=True) == parent, "unsafe-directory")
    st = parent.stat()
    check(stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid() and st.st_mode & 0o777 == 0o700, "unsafe-directory")
    for p in (parent, *parent.parents):
        check(not os.path.lexists(p / ".git") and not ((p / "HEAD").exists() and (p / "objects").exists()),
              "repository-output")
    payloads = {"traces.json": json.dumps(traces, indent=2) + "\n",
                "summary.md": summary(traces, meta),
                "aggregate.md": aggregate(traces, meta),
                "metadata.json": json.dumps(meta, indent=2) + "\n"}
    payloads["SHA256SUMS"] = "".join(hashlib.sha256(v.encode()).hexdigest() + "  " + k + "\n"
                                    for k, v in payloads.items())
    # A new private directory per run. Only a verified manifest marks a complete write.
    out = Path(tempfile.mkdtemp(prefix=meta["test"]+"-", dir=parent))
    try:
        for key, content in payloads.items():
            with (out / key).open("xb") as f:
                os.fchmod(f.fileno(), 0o600)
                f.write(content.encode())
                f.flush()
                os.fsync(f.fileno())
            check((out / key).read_bytes() == content.encode(), "write-failure")
    except (OSError, Refuse):
        (out / "SHA256SUMS").unlink(missing_ok=True)
        raise
    return out


def export(args):
    check(re.fullmatch(r"(?:SYN|INT|LOAD|NET)-[0-9]{3,6}", args.test), "invalid-test")
    check(hex_id(args.commit, (40,)) and hex_id(args.version, (40, 64)), "invalid-version")
    check(type(args.sampling) is int and 1 <= args.sampling <= 100, "invalid-sampling")
    expected = getattr(args, "expected_spans", None)
    check(expected is None or type(expected) is int and expected > 0, "invalid-expected-spans")
    path, params = query(args.trace, args.start, args.end, args.service, args.limit)
    data = fetch(args.url, path)
    traces, capped = normalize(data, params, args.sampling)
    status = "limit-reached" if capped else "sampled" if args.sampling < 100 else "observed"
    count = sum(map(len, traces))
    if expected is not None and count != expected:
        status = "count-mismatch"
    meta = dict(test=args.test, collectedKST=datetime.now(KST).isoformat(), query=params, status=status,
                samplingPercent=args.sampling, gitCommit=args.commit, deployment=args.version,
                traceCount=len(traces), spanCount=count, expectedSpans=expected,
                queryLimitReached=capped, populationComplete="unverified",
                missing="detected" if expected and count < expected else
                "possible" if status != "observed" else "unknown")
    return status, save(args.out, traces, meta)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Refuse("invalid-arguments")


def main():
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--url", default="http://127.0.0.1:9411")
    for name in ("test", "commit", "version", "out"):
        parser.add_argument("--"+name, required=True)
    parser.add_argument("--sampling", type=int, required=True)
    parser.add_argument("--trace")
    parser.add_argument("--service")
    parser.add_argument("--start", type=int)
    parser.add_argument("--end", type=int)
    parser.add_argument("--expected-spans", type=int, help="independent expected count for this query")
    parser.add_argument("--limit", type=int, default=50)
    try:
        args = parser.parse_args()
        # Overall network deadline in addition to per-socket timeout (macOS/Linux CLI).
        signal.signal(signal.SIGALRM, timeout)
        signal.alarm(TIMEOUT + 2)
        status, directory = export(args)
        print(status, directory.name)
        return 3 if status != "observed" else 0
    except Refuse as exc:
        print(str(exc), file=sys.stderr)
    except TimeoutError:
        print("timeout", file=sys.stderr)
    except (OSError, RuntimeError, ValueError):
        print("write-failure", file=sys.stderr)
    finally:
        signal.alarm(0)
    return 2


if __name__ == "__main__":
    sys.exit(main())
