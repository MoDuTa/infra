FROM python:3.13-slim@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f
WORKDIR /verify
COPY requirements.lock .
RUN python -m pip install --no-cache-dir --disable-pip-version-check --only-binary=:all: --require-hashes -r requirements.lock
COPY sql/ sql/
COPY *.py ./
USER 65534:65534
ENTRYPOINT ["python", "-B", "-u", "integration.py"]
