"""The runner has no user-supplied project, database, volume or cleanup target."""

import json
import os
import re
import secrets
import subprocess
from pathlib import Path

from fixtures import require

LABEL = "io.moduta.tenant-test"
COMPOSE = "com.docker.compose."
SERVICES = {"admin": {"account", "tenant", "gateway", "web"},
            "station": {"seoul", "daejeon"}}
COMMON = {"probe", "db", "kafka", "redis"}


def settings(env):
    require(env.get("TENANT_DATA_ENV") == "local-test", "set TENANT_DATA_ENV=local-test")
    forbidden = ("COMPOSE_", "DOCKER_", "PG", "DB_", "DATABASE_", "REDIS_", "KAFKA_",
                 "SPRING_", "BACKEND_DIR", "STATION_IMAGE", "PREFIX", "LIMIT_KEY", "TENANT_DATA_RUN",
                 "TENANT_DATA_PROJECT", "TENANT_DATA_VOLUME", "TENANT_DATA_DB", "POSTGRES_", "JDBC_")
    require(not any(k.startswith(forbidden) or (k.startswith("TENANT_DATA_") and k != "TENANT_DATA_ENV")
                    for k in env), "external service or Docker override")
    return {k: env[k] for k in ("HOME", "PATH", "TMPDIR") if k in env}


def local_socket(endpoint):
    allowed = {"/var/run/docker.sock", "/run/docker.sock", f"/run/user/{os.getuid()}/docker.sock",
               str(Path.home() / ".docker/run/docker.sock")}
    require(endpoint.startswith("unix://") and endpoint[7:] in allowed, "local Docker socket required")
    return endpoint[7:]


def owned(labels, project, nonce):
    require(re.fullmatch("td-[a-f0-9]{24}", project)
            and re.fullmatch("[a-f0-9]{32}", nonce) and labels
            and labels.get(COMPOSE + "project") == project and labels.get(LABEL) == nonce,
            "resource ownership mismatch")


def configure(config, mode, project, nonce, root):
    require(config["name"] == project and set(config["services"]) == SERVICES[mode] | COMMON,
            "unexpected Compose project or services")
    require(set(config["networks"]) == {"default"}, "unexpected network")
    network = config["networks"]["default"]
    # Some Compose versions serialize the default IP allocator as an empty object.
    require(network.get("ipam", {}) == {} and set(network) <= {"internal", "name", "ipam"}
            and network.get("internal") is True and network["name"] == project + "_default",
            "private network required")
    network["labels"] = {LABEL: nonce}
    volumes = config.get("volumes", {})
    require(set(volumes) == ({"keys"} if mode == "admin" else set()), "unknown volume")
    for name, spec in volumes.items():
        require(spec == {"name": project + "_" + name}, "volume injection")
        spec["labels"] = {LABEL: nonce}
    allowed = {str(root / p) for p in ("backend/local/local.yaml", "backend/local/init-schemas.sql",
                                        "scripts/k6", "tests/integration")}
    services = config["services"]
    for name, svc in services.items():
        require(not any(svc.get(k) for k in ("ports", "privileged", "devices", "volumes_from",
                                             "external_links", "container_name", "build", "extra_hosts",
                                             "secrets", "configs", "pid", "use_api_socket"))
                and svc.get("network_mode") in (None, "service:db"), "unexpected service settings")
        env = svc.get("environment", {})
        for key, target in (("SPRING_DATASOURCE_URL", "jdbc:postgresql://db:5432/moduta"),
                            ("SPRING_DATA_REDIS_HOST", "redis"), ("SPRING_KAFKA_BOOTSTRAP_SERVERS", "kafka:9092"),
                            ("MODUTA_GATEWAY_URL", "http://127.0.0.1:8080"), ("POSTGRES_DB", "moduta")):
            require(key not in env or env[key] == target, "unexpected service endpoint")
        for vol in svc.get("volumes", []):
            if vol["type"] == "bind":
                require(vol["source"] in allowed and vol.get("read_only") is True, "unexpected bind")
            else:
                require(name in ("account", "probe") and vol["type"] == "volume" and vol.get("source") in volumes
                        and vol["target"] == "/keys", "unknown persistent mount")
        svc["labels"] = {LABEL: nonce}
    # Even image-declared volumes stay in RAM and disappear with their containers.
    require(services["db"].get("tmpfs") == ["/var/lib/postgresql/data"], "database must be disposable")
    services["kafka"]["tmpfs"] = ["/var/lib/kafka/data", "/mnt/shared/config", "/etc/kafka/secrets"]
    services["redis"]["tmpfs"] = ["/data"]
    probe = services["probe"]
    probe.update(entrypoint=["sleep", "infinity"], command=[])
    if mode == "admin":
        # Leave Chromium alive across resets. Replace the DB and all application
        # processes in the probe's loopback namespace, keeping no published ports.
        probe.pop("network_mode")
        # Compose infers this edge from the original service:db namespace.
        probe.pop("depends_on", None)
        probe["networks"] = {"default": None}
        probe["volumes"].append({"type": "bind", "source": str(root / "suite"),
                                 "target": "/suite", "read_only": True})
        for name in SERVICES[mode] | {"db"}:
            services[name].pop("networks", None)
            services[name]["network_mode"] = "service:probe"
    return {k: config[k] for k in ("name", "services", "networks", "volumes") if k in config}


class Lab:
    def __init__(self, root, mode):
        self.root, self.mode = root, mode
        self.project = "td-" + secrets.token_hex(12)
        self.nonce = secrets.token_hex(16)
        self.env = settings(os.environ)
        endpoint = self.docker("context", "inspect", "--format", "{{.Endpoints.docker.Host}}").strip()
        require(Path(local_socket(endpoint)).is_socket(), "Docker socket unavailable")
        self.env.update(DOCKER_HOST=endpoint, COMPOSE_DISABLE_ENV_FILE="1")
        self.images, self.ids = {}, {}
        self.started = False
        self.file = root / "runtime.json"

    def docker(self, *args, stdin=None, timeout=240):
        proc = subprocess.run(["docker", *args], env=self.env, text=True, input=stdin,
                              capture_output=True, timeout=timeout)
        if proc.returncode:
            # Commands, raw service output and environment can contain credentials.
            errors = re.findall(r"(?i)handshake|connection refused|timeout|not found|no such file|"
                                r"unhealthy|conflict|permission denied|failed to solve|invalid|"
                                r"unknown flag|duplicate key|does not exist", proc.stderr)
            raise RuntimeError(f"docker {args[0]} ({proc.returncode}) " + " ".join(errors[-3:]))
        return proc.stdout

    def build(self, name, directory, *options):
        tag = self.project + "-" + name
        require(not self.docker("image", "ls", "-q", tag).strip(), "existing image")
        print("Build", name, flush=True)
        self.docker("build", "--label", LABEL + "=" + self.nonce, "-t", tag, *options, str(directory),
                    timeout=900)
        self.images[tag] = self.docker("image", "inspect", tag, "--format", "{{.Id}}").strip()

    def compose(self, *args):
        return self.docker("compose", "--env-file", "/dev/null", "-p", self.project,
                           "-f", str(self.file), *args, timeout=320)

    def resources(self, kind):
        args = ["--all", "--no-trunc"] if kind == "container" else (["--no-trunc"] if kind == "network" else [])
        return self.docker(kind, "ls", *args, "-q", "--filter",
                           "label=" + COMPOSE + "project=" + self.project).split()

    def inspect(self):
        """Validate the complete target set before removing even one resource."""
        ids = {}
        for kind in ("network", "volume", "container"):
            refs = self.resources(kind)
            if not refs:
                continue
            for item in json.loads(self.docker(kind, "inspect", *refs)):
                labels = item.get("Config", item).get("Labels")
                owned(labels, self.project, self.nonce)
                if kind == "container":
                    key = labels[COMPOSE + "service"]
                    require(key in SERVICES[self.mode] | COMMON and key not in ids
                            and item["Name"] == f"/{self.project}-{key}-1", "wrong container")
                    for mount in item["Mounts"]:
                        if mount["Type"] == "volume":
                            require(self.mode == "admin" and mount["Name"] == self.project + "_keys",
                                    "foreign volume attached")
                elif kind == "network":
                    key = "network"
                    require(item["Internal"] and item["Name"] == self.project + "_default",
                            "wrong network")
                else:
                    key = "keys"
                    require(self.mode == "admin" and item["Name"] == self.project + "_keys",
                            "wrong signing volume")
                value = item["Name"] if kind == "volume" else item["Id"]
                require(self.ids.get(key, value) == value, "resource identity changed")
                ids[key] = value
        return ids

    def start(self):
        require(not self.inspect(), "project already exists")
        require(not self.docker("volume", "ls", "-q", "--filter", "name=^" + self.project + "_")
                and not self.docker("network", "ls", "-q", "--filter", "name=^" + self.project + "_")
                and not self.docker("ps", "-aq", "--filter", "name=" + self.project), "name collision")
        self.env.update(PREFIX=self.project, BACKEND_DIR=str(self.root / "backend"),
                        STATION_IMAGE=self.project + "-station", LIMIT_KEY=secrets.token_hex(32))
        base = "auth" if self.mode == "admin" else "integration"
        source = self.root / "tests" / base / "compose.yaml"
        model = json.loads(self.docker("compose", "--env-file", "/dev/null", "-p", self.project,
                                       "-f", str(source), "config", "--format", "json"))
        self.file.write_text(json.dumps(configure(model, self.mode, self.project, self.nonce, self.root)))
        self.started = True
        self.up("probe")

    def up(self, *names):
        require(self.inspect() == self.ids, "unexpected resource set")
        self.compose("up", "-d", "--no-recreate", "--wait", "--wait-timeout", "180", *names)
        self.ids = self.inspect()
        require(all(n in self.ids for n in names), "missing service")

    def exec(self, service, *args, stdin=None):
        return self.docker("exec", "-i", self.ids[service], *args, stdin=stdin, timeout=300)

    def reset(self):
        require(set(self.ids) == SERVICES[self.mode] | COMMON | {"network"}
                | ({"keys"} if self.mode == "admin" else set()) and self.ids == self.inspect(),
                "incomplete or foreign reset target")
        for group in (SERVICES[self.mode], COMMON - {"probe"}):
            self.docker("container", "rm", "-f", *(self.ids[name] for name in group))
            for name in group:
                del self.ids[name]
        require(self.inspect() == self.ids, "reset incomplete")

    def close(self):
        if self.started:
            current = self.inspect()
            # A label query cannot prove ownership of an object that disappeared
            # or was replaced. Do not perform name-based bulk teardown.
            # Containers already removed by a partially interrupted reset are absent.
            # inspect() checked every surviving ID before it could reach this point.
            for group in (SERVICES[self.mode], COMMON - {"probe"}, {"probe"}):
                targets = [current[k] for k in group if k in current]
                if targets:
                    self.docker("container", "rm", "-f", *targets)
            if "keys" in current:
                require(self.inspect().get("keys") == current["keys"], "foreign volume")
                self.docker("volume", "rm", current["keys"])
            if "network" in current:
                self.docker("network", "rm", current["network"])
            require(not self.inspect(), "residual project resources")
        for tag, image in self.images.items():
            data = json.loads(self.docker("image", "inspect", tag))[0]
            require(data["Id"] == image and data["Config"]["Labels"][LABEL] == self.nonce,
                    "image ownership mismatch")
            self.docker("image", "rm", tag)
            require(not self.docker("image", "ls", "-q", tag).strip(), "residual project image")
