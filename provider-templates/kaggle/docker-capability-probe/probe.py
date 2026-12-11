"""Read-only Kaggle runtime probe for Docker daemon/container support.

This script never installs Docker, starts a daemon, uses sudo, requests
privileged mode, mounts host paths, or changes the Kaggle environment.
It only tests an already-present Docker CLI/daemon and, if a small image
is already cached, attempts one tightly constrained no-network container.
"""
from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import time
from pathlib import Path

OUTPUT = Path("/kaggle/working/omnigrid-docker-capabilities.json")
IMAGE = "busybox:1.36"


def run(command: list[str], timeout: int = 8) -> dict:
    try:
        completed = subprocess.run(
            command, capture_output=True, text=True, timeout=timeout, check=False
        )
        return {
            "available": True,
            "exit_code": completed.returncode,
            "stdout": (completed.stdout or "")[-4000:],
            "stderr": (completed.stderr or "")[-2000:],
        }
    except FileNotFoundError:
        return {"available": False, "reason": "executable_not_found"}
    except subprocess.TimeoutExpired:
        return {"available": False, "reason": "timeout"}
    except Exception as exc:
        return {"available": False, "reason": type(exc).__name__}


def main() -> dict:
    socket_path = Path("/var/run/docker.sock")
    docker_cli = shutil.which("docker")
    result = {
        "schema_version": 1,
        "probe": "omnigrid-kaggle-docker-capability",
        "observed_at_unix": int(time.time()),
        "runtime": {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "kernel": platform.release(),
            "uid": os.getuid() if hasattr(os, "getuid") else None,
            "is_root": bool(hasattr(os, "geteuid") and os.geteuid() == 0),
            "docker_cli_path": docker_cli,
            "docker_socket_exists": socket_path.exists(),
            "docker_socket_is_socket": socket_path.is_socket(),
            "docker_socket_accessible": os.access(socket_path, os.R_OK | os.W_OK),
            "cgroup_v2": Path("/sys/fs/cgroup/cgroup.controllers").exists(),
            "cgroup_v1": Path("/sys/fs/cgroup").exists(),
            "containerd_socket_exists": Path("/run/containerd/containerd.sock").exists(),
            "podman_socket_exists": Path("/run/podman/podman.sock").exists(),
        },
        "docker_version": None,
        "docker_info": None,
        "cached_test_image": False,
        "constrained_container_test": {
            "attempted": False,
            "success": False,
            "reason": "not_run",
        },
        "verdict": "not_verified",
        "limitations": [
            "This probe does not install or start a Docker daemon.",
            "A Docker CLI without a reachable daemon is not Docker hosting.",
            "A successful single-container test does not establish 24/7 hosting, "
            "public ingress, persistent storage, or permission to operate a "
            "multi-tenant Docker host.",
            "Kaggle quotas, session lifetime, and provider terms remain applicable.",
        ],
    }

    if not docker_cli:
        result["docker_version"] = {"available": False, "reason": "docker_cli_not_found"}
        result["docker_info"] = {"available": False, "reason": "docker_cli_not_found"}
    else:
        version = run(["docker", "version", "--format", "{{json .Server}}"])
        info = run(["docker", "info", "--format", "{{json .}}"], timeout=12)
        result["docker_version"] = version
        result["docker_info"] = info

        image_check = run(["docker", "image", "inspect", IMAGE])
        result["cached_test_image"] = image_check["available"] and image_check.get("exit_code") == 0

        daemon_ready = (
            version.get("available") and version.get("exit_code") == 0
            and info.get("available") and info.get("exit_code") == 0
        )
        if daemon_ready and result["cached_test_image"]:
            result["constrained_container_test"]["attempted"] = True
            container = run([
                "docker", "run", "--rm", "--pull=never",
                "--network=none", "--memory=64m", "--cpus=0.25",
                "--pids-limit=32", IMAGE, "true",
            ], timeout=20)
            result["constrained_container_test"].update({
                "success": container.get("available") and container.get("exit_code") == 0,
                "exit_code": container.get("exit_code"),
                "reason": "completed" if container.get("available") and container.get("exit_code") == 0
                          else container.get("reason", "container_run_failed"),
                "stderr": container.get("stderr", ""),
            })
        elif daemon_ready:
            result["constrained_container_test"]["reason"] = "test_image_not_cached_no_image_pull_attempted"

        if not daemon_ready:
            result["verdict"] = "docker_daemon_unavailable_or_unverified"
        elif result["constrained_container_test"]["success"]:
            result["verdict"] = "constrained_container_execution_verified"
        else:
            result["verdict"] = "daemon_reachable_but_container_execution_not_verified"

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
    print(f"\nMachine-readable report: {OUTPUT}")
    return result


if __name__ == "__main__":
    main()
