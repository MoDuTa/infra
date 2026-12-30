"""Offline regional namespace review. No cluster access, mutations or new RBAC."""
import argparse
import json
import re
import sys

SCOPE = "moduta.io/scope"
NAME = "kubernetes.io/metadata.name"


def approvals(pairs):
    tenants = {}
    for role, number in pairs:
        if (not isinstance(role, str) or not re.fullmatch("[a-z][a-z0-9-]{0,61}[a-z0-9]", role)
                or role in {"central", "ai", "monitoring", "platform"} or role in tenants
                or not isinstance(number, str) or not re.fullmatch("[0-9]{3}", number)
                or number == "000" or number in tenants.values()):
            raise ValueError("invalid or duplicate approved tenant")
        tenants[role] = number
    return tenants


# Reviewed GitOps identities, never inferred from observed labels.
TENANTS = approvals([("seoul", "001"), ("daejeon", "002")])


def namespaces(tenants=TENANTS):
    return {"region-" + number: role for role, number in approvals(tenants.items()).items()}


def candidates(tenants=TENANTS):
    return [dict(apiVersion="v1", kind="Namespace", metadata=dict(name=name, labels={SCOPE: "region"}))
            for name in namespaces(tenants)]


def check_inventory(data, tenants=TENANTS):
    """Require a complete, unfiltered /api/v1/namespaces response, not desired manifests."""
    expected = namespaces(tenants)
    if (not isinstance(data, dict) or data.get("kind") != "NamespaceList" or data.get("apiVersion") != "v1"
            or not isinstance(data.get("items"), list) or not isinstance(data.get("metadata"), dict)):
        raise ValueError("expected NamespaceList")
    meta = data["metadata"]
    if (not isinstance(meta.get("resourceVersion"), str) or not meta["resourceVersion"].strip()
            or meta.get("continue", "") != "" or meta.get("remainingItemCount", 0) != 0):
        raise ValueError("incomplete namespace inventory")
    seen = set()
    for item in data["items"]:
        # Kubernetes may omit type metadata on individual entries of a typed list.
        if (not isinstance(item, dict) or item.get("kind", "Namespace") != "Namespace"
                or item.get("apiVersion", "v1") != "v1" or not isinstance(item.get("metadata"), dict)):
            raise ValueError("invalid namespace entry")
        metadata = item["metadata"]
        name, labels = metadata.get("name"), metadata.get("labels")
        if (not isinstance(name, str) or not name or name in seen or not isinstance(labels, dict)
                or labels.get(NAME) != name or not all(isinstance(v, str) for v in labels.values())):
            raise ValueError("missing or conflicting namespace identity")
        seen.add(name)
        if name in expected:
            if labels.get(SCOPE) != "region":
                raise ValueError("missing or incorrect regional scope")
            if (metadata.get("deletionTimestamp") or not isinstance(item.get("status"), dict)
                    or item["status"].get("phase") != "Active"):
                raise ValueError("regional namespace not active")
        elif labels.get(SCOPE) == "region":
            raise ValueError("regional scope outside approval")
    if not expected.keys() <= seen:
        raise ValueError("approved namespace absent")


def unique(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError("duplicate JSON key")
    return dict(pairs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("render", "check"))
    if parser.parse_args().action == "render":
        print(json.dumps(dict(apiVersion="v1", kind="List", items=candidates()), indent=2))
    else:
        try:
            check_inventory(json.load(sys.stdin, object_pairs_hook=unique))
        except (ValueError, OSError, RecursionError):
            sys.exit("Invalid, incomplete or mislabelled namespace inventory")
        print("PASS approved region labels")
