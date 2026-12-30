"""Build only from the reviewed Git objects, never from a service working tree."""

import os
import shutil
import subprocess
from pathlib import Path

from fixtures import AUTH_TREE, BACKEND, WEB, require

ROOT = Path(__file__).resolve().parents[2]


def archive(repo, ref, dest, *paths):
    require(repo.is_absolute() and repo.is_dir(), "absolute Git checkout required")
    dest.mkdir(exist_ok=True)
    packed = subprocess.check_output(["git", "-C", repo, "archive", ref, *paths], stderr=subprocess.PIPE)
    subprocess.run(["tar", "xf", "-", "-C", dest], input=packed, check=True)
    require(not any(p.is_symlink() for p in dest.rglob("*")), "unexpected symlink in snapshot")


def prepare(tmp, mode, backend_ref=BACKEND):
    backend = tmp / "backend"
    archive(Path(os.environ["BACKEND_REPO"]), backend_ref, backend)
    # The private parent stays 0700. Linux bind mounts retain file modes even
    # when PostgreSQL and the JVM run under different container UIDs.
    for name in ("init-schemas.sql", "local.yaml"):
        (backend / "local" / name).chmod(0o644)
    for directory, files in {
        "tests/integration": ["compose.yaml", "probe.mjs", "seed.sql"],
        "scripts/kafka-outbox": ["compose.yaml"],
        "scripts/k6": ["checks.mjs", "config.mjs", "seoul.json", "daejeon.json"],
    }.items():
        (tmp / directory).mkdir(parents=True)
        for name in files:
            shutil.copyfile(ROOT / directory / name, tmp / directory / name)
    if mode == "admin":
        archive(Path(os.environ["WEB_REPO"]), WEB, tmp / "web")
        # Consume #37 directly from the infra checkout, never a moving remote branch.
        tree = subprocess.check_output(["git", "-C", ROOT, "rev-parse", "HEAD:tests/auth"],
                                       text=True, stderr=subprocess.PIPE).strip()
        require(tree == AUTH_TREE, "auth contract changed, review the integration pin")
        archive(ROOT, "HEAD", tmp, "tests/auth")
        suite = tmp / "suite"
        suite.mkdir()
        for name in ("fixtures.py", "browser.py", "admin.py"):
            shutil.copyfile(ROOT / "tests/tenant-data" / name, suite / name)


def jars(tmp, modules, docker):
    # A separate Dockerfile ignores the service runtime image's JAR-only build context.
    root = tmp / "backend"
    recipe = root / "rehearsal.Dockerfile"
    tasks = " ".join(":" + name.replace("/", ":") + ":bootJar" for name in modules)
    copies = "".join(f"COPY --from=compile /src/{m}/build/libs/app.jar /{m}/build/libs/app.jar\n"
                     for m in modules)
    recipe.write_text("FROM eclipse-temurin:21-jdk AS compile\nWORKDIR /src\nCOPY . .\n"
                      f"RUN sh gradlew --no-daemon --max-workers=2 {tasks}\nFROM scratch\n" + copies)
    (root / "rehearsal.Dockerfile.dockerignore").write_text(".git\n**/build\ndocs/\n")
    docker("build", "-f", str(recipe), "--output", f"type=local,dest={root}", str(root), timeout=900)
    require(all((root / m / "build/libs/app.jar").is_file() for m in modules), "missing service JAR")
