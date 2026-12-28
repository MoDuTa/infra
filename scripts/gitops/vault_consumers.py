"""Kustomize overlays for review, never part of live desired()."""

import argparse
import copy
import re

from catalog import SUBSCRIBERS, UNITS, dump, require, secret
from manifests import check_unit, decode, documents, render_one
from policy import canonical
from vault_contract import DB, FLYWAY, supplies


def public_db(uid, endpoint, approved_host):
    """Build both URLs from one separately attested direct RDS instance endpoint."""
    u = UNITS[uid]
    require(u.db and endpoint == approved_host and re.fullmatch(r"moduta-demo-postgres\.[a-z0-9]{1,63}"
                                  r"\.ap-northeast-2\.rds\.amazonaws\.com", endpoint),
            "expected direct Seoul DB instance endpoint")
    url = (f"jdbc:postgresql://{endpoint}:5432/moduta?sslmode=verify-full"
           "&sslrootcert=/etc/moduta/ca/rds.pem")
    return dict(apiVersion="v1", kind="ConfigMap", metadata=dict(namespace=u.namespace, name=u.name + "-db-public"),
                data=dict(SPRING_DATASOURCE_URL=url, SPRING_FLYWAY_URL=url))


def patch(u, job, *, lab=False):
    """Change only the references after the existing regional and image patches."""
    prefix = "/spec/template/spec"
    container = prefix + "/containers/0"
    ops = []
    if u.db:
        env = "SPRING_FLYWAY_URL" if job else "SPRING_DATASOURCE_URL"
        # URL and password positions are asserted against the original before replacement.
        index = 0 if job else 2 + int(u.key in SUBSCRIBERS)
        pos = container + f"/env/{index}"
        source = u.name + ("-flyway" if job else "-app")
        ops += [dict(op="test", path=pos, value=secret(env, source)),
                dict(op="replace", path=pos, value=dict(
                    name=env, valueFrom=dict(configMapKeyRef=dict(name=u.name + "-db-public", key=env))))]
    if not job:
        if u.db:
            password = container + f"/env/{index + 1}"
            ops += [dict(op="test", path=password, value=secret(DB, u.name + "-app")),
                    dict(op="remove", path=password)]
        ops += [dict(op="test", path=container + "/envFrom",
                     value=[dict(secretRef=dict(name=u.name + "-runtime"))]),
                dict(op="remove", path=container + "/envFrom"),
                dict(op="test", path=prefix + "/volumes/0/secret/secretName", value=u.name + "-hashes"),
                dict(op="replace", path=prefix + "/volumes/0/secret/secretName", value=u.name + "-token-hashes")]
        for entry in supplies(u.id, lab=lab):
            if entry.kind in {"app", "external"}:
                ops.extend(dict(op="add", path=container + "/env/-", value=secret(k, entry.name))
                           for k in entry.keys)
    for path, value in [(prefix + "/volumes", dict(name="ca", configMap=dict(name="moduta-ca"))),
                        (container + "/volumeMounts", dict(name="ca", mountPath="/etc/moduta/ca", readOnly=True))]:
        ops.append(dict(op="add", path=path if job else path + "/-", value=[value] if job else value))
    return dict(target=dict(kind="Job" if job else "Deployment"), patch=dump(ops))


def overlays(uid, restore=False, *, lab=False):
    u = UNITS[uid]
    if u.key == "admin-web":
        return []
    return [patch(u, job, lab=lab) for job in ([False, True] if u.db and not restore else [False])]


def verify_consumers(u, before, after, *, lab=False):
    """Rebuild references by name and compare every other field, including hooks and image."""
    expected = copy.deepcopy(before)
    rows = {s.kind: s for s in supplies(u.id, lab=lab)}
    for obj in expected:
        if obj["kind"] not in ("Deployment", "Job") or not rows:
            continue
        job = obj["kind"] == "Job"
        pod = obj["spec"]["template"]["spec"]
        c, = pod["containers"]
        require(pod["automountServiceAccountToken"] is False
                and pod["serviceAccountName"] == u.name + ("-flyway" if job else "-app"), "execution SA")
        if job:
            require("envFrom" not in c and c["env"][1] == secret(FLYWAY, rows["flyway"].name), "Flyway leak")
        else:
            require(c.pop("envFrom") == [dict(secretRef=dict(name=u.name + "-runtime"))]
                    and c["volumeMounts"][0] == dict(name="hashes", mountPath="/etc/moduta/hashes", readOnly=True)
                    and pod["volumes"][0] == dict(name="hashes", secret=dict(secretName=u.name + "-hashes")),
                    "legacy source drift")
            pod["volumes"][0]["secret"]["secretName"] = rows["hashes"].name
            c["env"] = [v for v in c["env"] if v["name"] != DB]
            for k in ("app", "external"):
                if k in rows:
                    c["env"].extend(secret(key, rows[k].name) for key in rows[k].keys)
        if u.db:
            url = "SPRING_FLYWAY_URL" if job else "SPRING_DATASOURCE_URL"
            entry, = [e for e in c["env"] if e["name"] == url]
            entry["valueFrom"] = dict(configMapKeyRef=dict(name=u.name + "-db-public", key=url))
        require(len({v["name"] for v in c["env"]}) == len(c["env"]), "env collision")
        pod.setdefault("volumes", []).append(dict(name="ca", configMap=dict(name="moduta-ca")))
        c.setdefault("volumeMounts", []).append(dict(name="ca", mountPath="/etc/moduta/ca", readOnly=True))
    require(canonical(expected) == canonical(after), "consumer or deployment semantics changed")


def render_candidate(files, uid, *, lab=False):
    u = UNITS[uid]
    values, restores = decode(files, True)
    require("image:" + uid in values, "missing rehearsal release")
    path = u.source + "/kustomization.yaml"
    inputs = {k: v for k, v in files.items() if k.startswith((u.source + "/", u.base + "/"))}
    before = render_one(u.source, tuple(sorted(inputs.items())))
    check_unit(u, before, values, restores)
    config, = documents(inputs[path])
    config.setdefault("patches", []).extend(overlays(uid, uid in restores, lab=lab))
    inputs[path] = dump(config)
    after = render_one(u.source, tuple(sorted(inputs.items())))
    check_unit(u, after, values, restores)
    verify_consumers(u, before, after, lab=lab)
    return after


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("unit", choices=sorted(UNITS))
    parser.add_argument("--restore", action="store_true")
    args = parser.parse_args()
    print(dump(dict(patches=overlays(args.unit, args.restore))), end="")
