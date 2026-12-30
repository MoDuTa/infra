import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tenant-data"))
import build


def docker(*args, timeout=300):
    subprocess.run(["docker", *args], timeout=timeout, check=True)


if __name__ == "__main__":
    backend = Path(os.environ["BACKEND_DIR"]) / "backend"
    build.archive(Path(os.environ["BACKEND_REPO"]), os.environ["BACKEND_REF"], backend)
    modules = ["services/" + name for name in ("mileage", "statistics", "rental-central")]
    build.jars(backend.parent, modules, docker)
    for module in modules:
        tag = os.environ["PREFIX"] + "-" + module.split("/")[-1]
        docker("build", "--build-arg", "MODULE_DIR=" + module, "-t", tag, str(backend))
