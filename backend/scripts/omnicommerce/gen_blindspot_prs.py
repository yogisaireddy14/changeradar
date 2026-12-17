"""PRs #315-#317: a breakage no contract rule describes, with hand-written (not oracle) labels.

A shared settings file (shared/config/customer-contact.properties) is read directly by notification-service. Renaming a
key in it breaks notification-service, but no API route, event schema or migration changes, and no service.json
declares the dependency — so the impact oracle cannot see it. The expected answers here were written by hand.

  #315 rename the key, notification-service not updated  -> blocked, notification-service impacted
  #316 rename the key and update notification-service    -> not blocked
  #317 change a shared value nothing references           -> not blocked, but "not verified" (Medium, not Low)

Run after gen_pr_scenarios.py and gen_holdout_prs.py (gen_pr_scenarios.py deletes all pr/* branches).
"""
import argparse, json, subprocess
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("--repo", required=True)
ap.add_argument("--golden", default=str(Path(__file__).resolve().parents[2] / "data/omnicommerce/golden/pr.jsonl"))
a = ap.parse_args()
REPO = Path(a.repo)
GIT = ["git", "-c", "user.name=OmniCommerce Dev", "-c", "user.email=dev@omnicommerce.example"]
SETTINGS = "shared/config/customer-contact.properties"
READER = "services/notification-service/server.js"


def sh(*args):
    return subprocess.run(list(args), cwd=REPO, check=True, capture_output=True, text=True).stdout


def sub(path, old, new):
    p = REPO / path; t = p.read_text(); assert old in t, (path, old); p.write_text(t.replace(old, new, 1))


sh("git", "checkout", "-q", "main")
if not (REPO / SETTINGS).exists():
    (REPO / SETTINGS).parent.mkdir(parents=True, exist_ok=True)
    (REPO / SETTINGS).write_text("# Customer contact settings shared by services that contact customers (owned by user-service)\n"
                                 "customer.contact.email=email\ncustomer.contact.phone=phone\n")
    sub(READER, "const SERVICE = 'notification-service';\n", "const SERVICE = 'notification-service';\nconst fs = require('fs');\n"
        "const contact = Object.fromEntries(fs.readFileSync(__dirname + '/../../shared/config/customer-contact.properties', 'utf8')\n"
        "  .split('\\n').filter((l) => l.includes('=') && !l.startsWith('#')).map((l) => l.split('=')));\n"
        "const EMAIL_FIELD = contact['customer.contact.email'];  // which user field holds the order-email address\n")
    sh(*GIT, "add", "-A"); sh(*GIT, "commit", "-qm", "Shared customer contact settings read by notification-service")

RENAME = ("customer.contact.email=email", "customer.contact.email_address=email_address")
CASES = [
    (315, "user-rename-contact-email-setting", "User: rename contact email setting to email_address", [lambda: sub(SETTINGS, *RENAME)],
     {"changed_services": [], "impacted_services": ["notification-service"], "breaking": True, "blocked": True, "risk_band": "Medium", "must_mention": ["customer.contact.email"]}),
    (316, "user-rename-contact-email-and-update-notification", "User + notification: rename contact email setting together",
     [lambda: sub(SETTINGS, *RENAME), lambda: sub(READER, "contact['customer.contact.email']", "contact['customer.contact.email_address']")],
     {"changed_services": ["notification-service"], "impacted_services": [], "breaking": True, "blocked": False, "risk_band": "Medium", "must_mention": []}),
    (317, "user-change-phone-field-value", "User: point phone contact setting at mobile_phone",
     [lambda: sub(SETTINGS, "customer.contact.phone=phone", "customer.contact.phone=mobile_phone")],
     {"changed_services": [], "impacted_services": [], "breaking": False, "blocked": False, "risk_band": "Medium", "must_mention": []}),
]
out = []
for n, slug, title, edits, expected in CASES:
    branch = f"pr/{n}-{slug}"
    if sh("git", "branch", "--list", branch).strip():
        sh("git", "branch", "-D", branch)
    sh("git", "checkout", "-q", "-b", branch, "main")
    for e in edits:
        e()
    sh(*GIT, "commit", "-qam", title)
    files = sh("git", "diff", "--name-only", "main...HEAD").split()
    sh("git", "checkout", "-q", "main")
    out.append({"id": f"omni-pr-{n}", "dataset": "omnicommerce", "suite": "pr", "split": "holdout", "category": "hand_labelled:shared_config",
                "label_source": "human", "repository": "omni-git/omnicommerce", "pr": n, "branch": branch, "title": title, "files": files, "expected": expected})
golden = Path(a.golden)
keep = [l for l in golden.read_text().splitlines() if l.strip() and json.loads(l)["pr"] not in {c[0] for c in CASES}]
golden.write_text("\n".join(keep + [json.dumps(o) for o in out]) + "\n")
print(f"{len(out)} hand-labelled PR cases written to {golden}")
