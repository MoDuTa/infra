"""Reviewed Zipkin runtime pins shared by renderer checks and Docker rehearsal."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "gitops"))
from regions import NAME, SCOPE, namespaces  # noqa: E402

NAMESPACES = {"central": "central", **namespaces()}
CENTRAL = frozenset("account billing gateway mileage notification payment policy rental settlement simulator "
                    "statistics tenant".split())
REGIONAL = frozenset("bike field-ops integration prediction rental report station".split())

IMAGE = "openzipkin/zipkin:3.6.1@sha256:d17e856dcbba7ffeefbbfc252f89ab78a4ab6faed47e646d46daad78f91b5ee2"
OPTIONS = "-Xms128m -Xmx512m -XX:+ExitOnOutOfMemoryError"
