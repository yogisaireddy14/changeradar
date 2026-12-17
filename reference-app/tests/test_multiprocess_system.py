"""Multi-process, multi-language runtime test (Python FastAPI + Node.js services, separate OS processes).

Runs the real system from the main branch and from the PR branches created by scripts/create_pr_scenario.py,
and captures the OTLP spans the services export. Skipped if Node.js is not installed.
"""
import json
import time
import shutil
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import run_services  # noqa: E402

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="Node.js is required for payment/notification services")


class Collector(BaseHTTPRequestHandler):
    spans: list = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        for rs in body["resourceSpans"]:
            service = rs["resource"]["attributes"][0]["value"]["stringValue"]
            for ss in rs["scopeSpans"]:
                for s in ss["spans"]:
                    attrs = {a["key"]: a["value"]["stringValue"] for a in s.get("attributes", [])}
                    Collector.spans.append({"service": service, **attrs})
        self.send_response(200); self.end_headers(); self.wfile.write(b"{}")

    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
def scenario(tmp_path_factory):
    root = tmp_path_factory.mktemp("scenario")
    subprocess.run([sys.executable, str(ROOT / "scripts" / "create_pr_scenario.py"), str(root)], check=True, capture_output=True)
    return root / "changeradar-reference" / "reference-commerce"


def checkout():
    req = urllib.request.Request("http://127.0.0.1:8200/api/checkout", method="POST", headers={"Content-Type": "application/json"},
                                 data=json.dumps({"user_id": "u-1", "product_id": "sku-100", "quantity": 1}).encode())
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def run_branch(repo: Path, branch: str, tmp: Path, env=None):
    tree = tmp / branch.replace("/", "_")
    subprocess.run(["git", "-C", str(repo), "worktree", "add", "--detach", str(tree), branch], check=True, capture_output=True)
    pids = run_services.start(tree, env_extra=env, log_dir=tmp / "logs" / tree.name)
    try:
        result = checkout()
        time.sleep(1.5)  # span export is asynchronous (background threads in each service)
        return result
    finally:
        run_services.stop_pids(pids)


def test_main_branch_checkout_crosses_python_and_node_with_traces(scenario, tmp_path):
    server = HTTPServer(("127.0.0.1", 0), Collector)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    Collector.spans = []
    try:
        status, body = run_branch(scenario, "main", tmp_path, {"CHANGERADAR_OTLP_URL": f"http://127.0.0.1:{server.server_port}/v1/traces"})
    finally:
        server.shutdown()  # run_branch only returns after the processes stopped, so all exports have been attempted
    assert status in (200, 201), body
    peers = {(s["service"], s.get("peer.service")) for s in Collector.spans if s.get("peer.service")}
    assert ("order-service", "payment-service") in peers and ("gateway-service", "order-service") in peers
    services = {s["service"] for s in Collector.spans}
    assert {"payment-service", "notification-service"} <= services  # Node.js processes exported spans too


def test_consistent_pr_works_and_provider_only_pr_breaks_checkout(scenario, tmp_path):
    ok_status, ok_body = run_branch(scenario, "pr/101-payment-currency", tmp_path)
    assert ok_status in (200, 201), ok_body
    bad_status, bad_body = run_branch(scenario, "pr/102-payment-currency-provider-only", tmp_path)
    assert bad_status == 400
    assert "currency" in json.dumps(bad_body) and "payment" in json.dumps(bad_body)
