"""Negative cases use in-memory observations. No Docker daemon or application is touched."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import build
from isolation import COMMON, COMPOSE, LABEL, SERVICES, Lab, configure, local_socket, owned, settings

PROJECT = "td-" + "a" * 24
RUN = "b" * 32


def model():
    services = {name: {} for name in SERVICES["admin"] | COMMON}
    services["db"]["tmpfs"] = ["/var/lib/postgresql/data"]
    services["probe"].update(network_mode="service:db", volumes=[], depends_on={"db": {}})
    return dict(name=PROJECT, networks={"default": dict(name=PROJECT + "_default", internal=True)},
                volumes={"keys": dict(name=PROJECT + "_keys")}, services=services)


def rendered(data):
    return configure(data, "admin", PROJECT, RUN, Path("/synthetic"))


def lab():
    obj = Lab.__new__(Lab)
    obj.project, obj.nonce, obj.mode = PROJECT, RUN, "admin"
    obj.started = True
    obj.ids = {key: "owned-" + key for key in SERVICES["admin"] | COMMON | {"network", "keys"}}
    obj.docker = Mock()
    obj.images = {}
    return obj


class Isolation(unittest.TestCase):
    def test_only_disposable_bind_copies_are_readable_by_service_uids(self):
        def archive(_, __, dest):
            local = dest / "local"
            local.mkdir(parents=True)
            for name in ("init-schemas.sql", "local.yaml", "other"):
                (local / name).touch(mode=0o600)

        with tempfile.TemporaryDirectory() as directory, patch.dict("os.environ", BACKEND_REPO="/unused"):
            root = Path(directory)
            with patch.object(build, "archive", side_effect=archive):
                build.prepare(root, "station")
            self.assertEqual(root.stat().st_mode & 0o077, 0)
            local = root / "backend/local"
            for name in ("init-schemas.sql", "local.yaml"):
                self.assertEqual((local / name).stat().st_mode & 0o777, 0o644)
            self.assertEqual((local / "other").stat().st_mode & 0o777, 0o600)

    def test_explicit_local_target_only(self):
        for env in ({}, {"TENANT_DATA_ENV": "demo"}, {"TENANT_DATA_ENV": "prod"}):
            with self.assertRaisesRegex(ValueError, "local-test"):
                settings(env)
        self.assertEqual(settings({"TENANT_DATA_ENV": "local-test", "UNRELATED": "ignored"}), {})

    def test_external_connection_and_target_overrides(self):
        for key in ("DATABASE_URL", "PGHOST", "SPRING_DATASOURCE_URL", "REDIS_HOST",
                    "COMPOSE_PROJECT_NAME", "DOCKER_CONTEXT", "DOCKER_HOST", "COMPOSE_FILE",
                    "TENANT_DATA_VOLUME", "TENANT_DATA_RUN", "TENANT_DATA_PROJECT"):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "override"):
                settings({"TENANT_DATA_ENV": "local-test", key: "outside.invalid"})

    def test_reject_remote_context_and_arbitrary_socket(self):
        for address in ("tcp://outside.invalid", "ssh://outside.invalid", "unix:///other.sock"):
            with self.assertRaisesRegex(ValueError, "socket"):
                local_socket(address)

    def test_mismatched_run_or_project(self):
        labels = {COMPOSE + "project": PROJECT, LABEL: RUN}
        owned(labels, PROJECT, RUN)
        for project, nonce in [(PROJECT, "0" * 32), ("td-" + "1" * 24, RUN), ("demo", RUN)]:
            with self.assertRaisesRegex(ValueError, "ownership"):
                owned(labels, project, nonce)

    def test_browser_outlives_database_without_circular_dependency(self):
        data = rendered(model())
        self.assertNotIn("depends_on", data["services"]["probe"])
        self.assertEqual(data["services"]["db"]["network_mode"], "service:probe")
        for section in ("services", "networks", "volumes"):
            for obj in data[section].values():
                self.assertEqual(obj["labels"], {LABEL: RUN})

    def test_reject_mounted_storage_and_external_volumes(self):
        for mount in [dict(type="bind", source="/other", read_only=True), dict(type="volume", source="other")]:
            data = model()
            data["services"]["db"]["volumes"] = [mount]
            with self.assertRaises(ValueError):
                rendered(data)
        data = model()
        data["volumes"]["keys"]["external"] = True
        with self.assertRaisesRegex(ValueError, "volume injection"):
            rendered(data)

    def test_network_or_database_not_disposable(self):
        data = model()
        data["networks"]["default"]["internal"] = False
        with self.assertRaisesRegex(ValueError, "network"):
            rendered(data)
        data = model()
        data["services"]["db"]["tmpfs"] = []
        with self.assertRaisesRegex(ValueError, "disposable"):
            rendered(data)

    def test_modified_compose_cannot_redirect_the_service(self):
        for key in ("SPRING_DATASOURCE_URL", "SPRING_DATA_REDIS_HOST", "SPRING_KAFKA_BOOTSTRAP_SERVERS",
                    "MODUTA_GATEWAY_URL", "POSTGRES_DB"):
            data = model()
            data["services"]["account"]["environment"] = {key: "outside.invalid"}
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "endpoint"):
                rendered(data)

    def test_changed_network_driver_and_host_alias_are_not_local_defaults(self):
        data = model()
        data["networks"]["default"]["ipam"] = {}
        rendered(data)
        data = model()
        data["networks"]["default"]["ipam"] = {"driver": "outside"}
        with self.assertRaisesRegex(ValueError, "network"):
            rendered(data)
        data = model()
        data["networks"]["default"]["driver"] = "other"
        with self.assertRaisesRegex(ValueError, "network"):
            rendered(data)
        data = model()
        data["services"]["db"]["extra_hosts"] = ["db:host-gateway"]
        with self.assertRaisesRegex(ValueError, "service settings"):
            rendered(data)

    def test_owner_mismatch_stops_reset_and_cleanup_before_removal(self):
        for operation in (Lab.reset, Lab.close):
            obj = lab()
            obj.resources = lambda kind: ["item"] if kind == "volume" else []
            obj.docker.return_value = json.dumps([{"Name": PROJECT + "_keys",
                                                  "Labels": {COMPOSE + "project": PROJECT}}])
            with self.assertRaisesRegex(ValueError, "ownership"):
                operation(obj)
            obj.docker.assert_called_once_with("volume", "inspect", "item")

    def test_changed_container_id_or_missing_service_blocks_reset(self):
        for change in ("replace", "missing"):
            obj = lab()
            observed = obj.ids.copy()
            if change == "replace":
                observed["db"] = "foreign"
            else:
                del observed["redis"]
            obj.inspect = Mock(return_value=observed)
            with self.assertRaisesRegex(ValueError, "reset target"):
                obj.reset()
            obj.docker.assert_not_called()

    def test_interrupted_reset_only_cleans_verified_survivors(self):
        obj = lab()
        resources = obj.ids.copy()
        obj.inspect = Mock(side_effect=lambda: resources.copy())

        def remove(kind, action, *targets):
            self.assertEqual(action, "rm")
            if "owned-db" in targets:
                raise InterruptedError()
            for key in list(resources):
                if resources[key] in targets:
                    del resources[key]
        obj.docker.side_effect = remove
        with self.assertRaises(InterruptedError):
            obj.reset()
        self.assertEqual(set(resources), COMMON | {"keys", "network"})
        obj.docker.side_effect = lambda *args: [resources.pop(k) for k in list(resources)
                                               if resources[k] in args]
        obj.close()
        self.assertEqual(resources, {})
