"""Validate local objects against pinned OpenAPI definitions. Fetch only on request."""

import argparse
import hashlib
import json
import os
from pathlib import Path
from urllib.request import urlopen

from jsonschema import Draft4Validator
import yaml

SOURCES = {
    "swagger.json": (
        "https://raw.githubusercontent.com/kubernetes/kubernetes/v1.36.1/api/openapi-spec/swagger.json",
        "dcede2063da1d7ad62ecb5af8adb6d7fabd0b52385a7fa0048afb491dac90450",
    ),
    "cert-manager.crds.yaml": (
        "https://github.com/cert-manager/cert-manager/releases/download/v1.22.0/cert-manager.crds.yaml",
        "176cc64b25b0fe068bc2e5f474d29e0e2f11114d1cc9e313dd5e5035be48cf1c",
    ),
}


def schema_files(fetch=False):
    directory = Path(os.environ["ALB_SCHEMA_DIR"])
    if fetch:
        directory.mkdir(parents=True, exist_ok=True)
    data = {}
    for name, (url, digest) in SOURCES.items():
        path = directory / name
        if fetch and not path.exists():
            with urlopen(url, timeout=45) as response:
                content = response.read()
        else:
            content = path.read_bytes()
        if hashlib.sha256(content).hexdigest() != digest:
            raise ValueError(f"스키마 SHA-256 불일치 {name}")
        if fetch and not path.exists():
            with path.open("xb") as output:
                output.write(content)
        data[name] = content
    return data


def validators(controller):
    data = schema_files()
    definitions = json.loads(data["swagger.json"])["definitions"]
    schemas = {}
    for name, schema in definitions.items():
        # OpenAPI v2 models IntOrString as a string with a special format.
        if schema.get("format") == "int-or-string":
            schema["type"] = ["integer", "string"]
        if "properties" in schema and not schema.get("x-kubernetes-preserve-unknown-fields"):
            schema.setdefault("additionalProperties", False)
        for gvk in schema.get("x-kubernetes-group-version-kind", []):
            version = "/".join(filter(None, [gvk["group"], gvk["version"]]))
            schemas[version, gvk["kind"]] = Draft4Validator({
                "$ref": "#/definitions/" + name, "definitions": definitions,
            })

    cert = yaml.safe_load_all(data["cert-manager.crds.yaml"])
    for obj in [*cert, *controller]:
        if not obj or obj["kind"] != "CustomResourceDefinition":
            continue
        spec = obj["spec"]
        for v in spec["versions"]:
            if v["served"]:
                key = (spec["group"] + "/" + v["name"], spec["names"]["kind"])
                schemas[key] = Draft4Validator(v["schema"]["openAPIV3Schema"])
    return schemas


def validate_documents(documents, schemas):
    seen = set()
    for doc in documents:
        key = doc["apiVersion"], doc["kind"]
        meta = doc["metadata"]
        identity = (*key, meta.get("namespace"), meta["name"])
        if identity in seen or key not in schemas:
            raise ValueError(f"중복 리소스 또는 스키마 없음 {identity}")
        seen.add(identity)
        schemas[key].validate(doc)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true", help="누락된 공개 스키마 다운로드")
    options = parser.parse_args()
    schema_files(options.fetch)
    print("Kubernetes v1.36.1 및 cert-manager v1.22.0 스키마 SHA-256 확인 완료")
