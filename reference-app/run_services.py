"""Start/stop the multi-process reference system (no Docker, no Java).

    python run_services.py start            # start all six services, wait for /health
    python run_services.py status
    python run_services.py stop
    python run_services.py start --otlp http://127.0.0.1:8000/api/v1/operations/otlp/v1/traces --application-id <id>

Python services run with uvicorn; payment/notification run with Node.js (node on PATH).
PIDs are stored in .run/services.json. Works on Windows and Linux.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TOPOLOGY = json.loads((ROOT / "services" / "topology.json").read_text(encoding="utf-8"))["services"]
RUN_DIR = ROOT / ".run"
PID_FILE = RUN_DIR / "services.json"


def command_for(name: str, spec: dict, root: Path = ROOT) -> list[str]:
    if spec["language"] == "python":
        module = "services." + Path(spec["path"]).name + ".main:app"
        return [sys.executable, "-m", "uvicorn", module, "--host", "127.0.0.1", "--port", str(spec["port"]), "--log-level", "warning"]
    node = shutil.which("node")
    if not node:
        raise RuntimeError("Node.js is required for the JavaScript services (node not found on PATH).")
    return [node, str(root / spec["path"] / "server.js")]


def healthy(port: int) -> dict | None:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1) as resp:
            return json.loads(resp.read())
    except Exception:
        return None


def start(root: Path = ROOT, env_extra: dict | None = None, wait: float = 30.0, log_dir: Path | None = None) -> dict:
    """Start every service from ``root`` (a checkout of this reference app). Returns {service: pid}."""
    topology = json.loads((root / "services" / "topology.json").read_text(encoding="utf-8"))["services"]
    log_dir = log_dir or (root / ".run" / "logs")
    log_dir.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "PYTHONPATH": str(root), **(env_extra or {})}
    pids = {}
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    for name, spec in topology.items():
        if healthy(spec["port"]):
            raise RuntimeError(f"Port {spec['port']} for {name} is already in use; stop the running system first.")
        log = open(log_dir / f"{name}.log", "w", encoding="utf-8")
        proc = subprocess.Popen(command_for(name, spec, root), cwd=str(root), env={**env, "PORT": str(spec["port"])},
                                stdout=log, stderr=subprocess.STDOUT, creationflags=flags)
        pids[name] = proc.pid
    deadline = time.time() + wait
    pending = dict(topology)
    while pending and time.time() < deadline:
        for name in list(pending):
            if healthy(pending[name]["port"]):
                pending.pop(name)
        time.sleep(0.2)
    if pending:
        stop_pids(pids)
        raise RuntimeError(f"Services failed health check: {', '.join(pending)} (see {log_dir})")
    return pids


def stop_pids(pids: dict) -> None:
    for pid in pids.values():
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
            else:
                os.kill(pid, signal.SIGTERM)
        except (ProcessLookupError, OSError):
            pass
    deadline = time.time() + 10  # wait until ports are released so a restart (e.g. another branch) can bind
    while time.time() < deadline:
        alive = False
        for pid in pids.values():
            try:
                os.kill(pid, 0) if os.name != "nt" else None
                if os.name != "nt":
                    finished, _ = os.waitpid(pid, os.WNOHANG)
                    alive = alive or finished == 0
            except (ChildProcessError, ProcessLookupError, OSError):
                pass
        if not alive:
            break
        time.sleep(0.1)


def report_deployment(args, root: Path) -> None:
    """What a CI/CD pipeline does after deploying: tell ChangeRadar which version (and PR) went live."""
    version = args.version
    if not version:
        try:
            version = subprocess.check_output(["git", "-C", str(root), "describe", "--always", "--dirty"], text=True).strip()
        except Exception:
            version = "unknown"
    body = {"application_id": args.application_id, "environment": args.environment, "version": version, "status": "succeeded",
            "repository": args.repository, "pr_number": args.pr, "strategy": "rolling",
            "metadata": {"services": list(TOPOLOGY), "source": "run_services.py"}}
    headers = {"Content-Type": "application/json"}
    if os.getenv("CHANGERADAR_TOKEN"):
        headers["Authorization"] = "Bearer " + os.environ["CHANGERADAR_TOKEN"]
    req = urllib.request.Request(args.report_deployment.rstrip("/") + "/operations/deployments", data=json.dumps(body).encode(), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=10) as resp:
        print("deployment recorded:", json.loads(resp.read()).get("id"), version)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["start", "stop", "status"])
    parser.add_argument("--otlp", help="ChangeRadar OTLP traces URL")
    parser.add_argument("--application-id", help="ChangeRadar application id for exported spans")
    parser.add_argument("--root", help="run the services from this checkout (e.g. a worktree of a PR branch)")
    parser.add_argument("--report-deployment", metavar="API", help="ChangeRadar API base (…/api/v1): record this start as a deployment")
    parser.add_argument("--version", default=None, help="version label for the deployment record (default: git describe)")
    parser.add_argument("--repository", default=None, help="repository name for the deployment record")
    parser.add_argument("--pr", type=int, default=None, help="PR number shipped by this deployment (links it to the analysis)")
    parser.add_argument("--environment", default="staging")
    args = parser.parse_args()
    root = Path(args.root).resolve() if args.root else ROOT
    if args.action == "start":
        extra = {}
        if args.otlp:
            extra["CHANGERADAR_OTLP_URL"] = args.otlp
        if args.application_id:
            extra["CHANGERADAR_APPLICATION_ID"] = args.application_id
        pids = start(root, env_extra=extra)
        if args.report_deployment:
            report_deployment(args, root)
        RUN_DIR.mkdir(exist_ok=True)
        PID_FILE.write_text(json.dumps(pids, indent=2))
        for name, spec in TOPOLOGY.items():
            print(f"{name:22} {spec['language']:10} http://127.0.0.1:{spec['port']}  pid {pids[name]}")
    elif args.action == "stop":
        if PID_FILE.exists():
            stop_pids(json.loads(PID_FILE.read_text()))
            PID_FILE.unlink()
        print("stopped")
    else:
        for name, spec in TOPOLOGY.items():
            h = healthy(spec["port"])
            print(f"{name:22} {'UP' if h else 'DOWN':5} port {spec['port']}" + (f" pid {h.get('pid')}" if h else ""))


if __name__ == "__main__":
    main()
