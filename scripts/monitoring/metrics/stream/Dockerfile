# Use scripts/ as build context. No fixture, database client or credentials.
FROM python:3.13-slim@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f
COPY kafka-outbox/requirements.lock /tmp/pins
RUN sed -n '/^confluent-kafka==/,$p' /tmp/pins > /tmp/client \
    && grep -q '^confluent-kafka==' /tmp/client \
    && python -m pip install --no-cache-dir --disable-pip-version-check --only-binary=:all: --require-hashes -r /tmp/client
COPY monitoring/metrics/stream/collector.py /observer.py
USER 65534:65534
ENTRYPOINT ["python", "-Bu", "/observer.py", "/etc/stream/routes.json"]
