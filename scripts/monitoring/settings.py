"""Reviewed Zipkin runtime pins shared by renderer checks and Docker rehearsal."""

IMAGE = "openzipkin/zipkin:3.6.1@sha256:d17e856dcbba7ffeefbbfc252f89ab78a4ab6faed47e646d46daad78f91b5ee2"
OPTIONS = "-Xms128m -Xmx512m -XX:+ExitOnOutOfMemoryError"
