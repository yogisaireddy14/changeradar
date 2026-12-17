"""Create a git repository of the multi-process reference system with real multi-language PR branches.

    python scripts/create_pr_scenario.py <root>        # creates <root>/changeradar-reference/reference-commerce

Branches (ChangeRadar's local_git provider treats pr/<N>-<slug> branches as pull requests):
  main                                  baseline (Python gateway/catalog/inventory/order, Node payment/notification)
  pr/101-payment-currency               consistent cross-language change:
                                          payment (JS) requires `currency`, order (Python) sends it,
                                          notification (JS) includes it in the message
  pr/102-payment-currency-provider-only provider-only change: payment (JS) requires `currency`;
                                          order (Python) is NOT updated → the order→payment contract breaks

Nothing is pushed anywhere. To validate on GitHub, push this repository and open the two branches as PRs.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
ENV = {**os.environ, "GIT_AUTHOR_NAME": "Reference Bot", "GIT_AUTHOR_EMAIL": "reference@changeradar.local",
       "GIT_COMMITTER_NAME": "Reference Bot", "GIT_COMMITTER_EMAIL": "reference@changeradar.local"}

ARCHITECTURE = """# Reference Commerce architecture

Services (each runs as a separate process, see services/topology.json):

- gateway-service (Python) calls order-service and catalog-service.
- order-service (Python) calls catalog-service, inventory-service, payment-service and notification-service.
- catalog-service (Python), inventory-service (Python).
- payment-service (JavaScript, Node.js) exposes POST /api/payments/charge.
- notification-service (JavaScript, Node.js) exposes POST /api/notifications.
"""


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True, env=ENV).stdout


def edit(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    if old not in text:
        raise RuntimeError(f"Expected text not found in {path}: {old[:60]!r}")
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def payment_requires_currency(repo: Path) -> None:
    edit(repo / "services/payment/server.js", 'const MAX_AMOUNT = 5000;', 'const MAX_AMOUNT = 5000;\nconst SUPPORTED_CURRENCIES = ["INR", "USD", "EUR"];')
    edit(repo / "services/payment/server.js",
         '  if (body.amount <= 0 || body.amount > MAX_AMOUNT) {',
         '  if (!body.currency) {\n    return [400, { detail: "currency is required" }];\n  }\n'
         '  if (!SUPPORTED_CURRENCIES.includes(body.currency)) {\n    return [422, { detail: "unsupported currency" }];\n  }\n'
         '  if (body.amount <= 0 || body.amount > MAX_AMOUNT) {')
    edit(repo / "services/payment/server.js", 'status: "CAPTURED", amount: body.amount }', 'status: "CAPTURED", amount: body.amount, currency: body.currency }')


def create(root: Path) -> Path:
    repo = root / "changeradar-reference" / "reference-commerce"
    if repo.exists():
        shutil.rmtree(repo)
    repo.mkdir(parents=True)
    shutil.copytree(SRC / "services", repo / "services", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    shutil.copy2(SRC / "run_services.py", repo / "run_services.py")
    (repo / "docs").mkdir()
    (repo / "docs" / "architecture.md").write_text(ARCHITECTURE, encoding="utf-8")
    (repo / "requirements.txt").write_text("fastapi\nuvicorn\npydantic\n", encoding="utf-8")
    (repo / ".gitignore").write_text(".run/\n__pycache__/\n", encoding="utf-8")
    git(repo, "init", "-q", "-b", "main")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "Reference commerce baseline: 4 Python + 2 Node services")

    git(repo, "checkout", "-q", "-b", "pr/101-payment-currency")
    payment_requires_currency(repo)
    edit(repo / "services/order/main.py",
         '{"user_id": req.user_id, "amount": amount})',
         '{"user_id": req.user_id, "amount": amount, "currency": req.currency})')
    edit(repo / "services/order/main.py",
         '{"order_id": order_id, "user_id": req.user_id, "amount": amount})',
         '{"order_id": order_id, "user_id": req.user_id, "amount": amount, "currency": req.currency})')
    edit(repo / "services/order/main.py", '"amount": amount, "payment_id"', '"amount": amount, "currency": payment.get("currency"), "payment_id"')
    edit(repo / "services/notification/server.js", 'confirmed for ${body.amount}`', 'confirmed for ${body.amount} ${body.currency || ""}`.trim()')
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "Require currency on payment charges across order, payment and notification",
        "-m", "Payment (Node) validates currency; Order (Python) forwards it; Notification (Node) shows it.")

    git(repo, "checkout", "-q", "main")
    git(repo, "checkout", "-q", "-b", "pr/102-payment-currency-provider-only")
    payment_requires_currency(repo)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "Require currency on payment charges (payment service only)")
    git(repo, "checkout", "-q", "main")
    return repo


if __name__ == "__main__":
    target = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
    print(create(target))
