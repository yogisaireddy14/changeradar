"""Held-out PRs (#301+) with edit styles and services the scenario generator never uses.

Labels come from the impact oracle (repo ground truth), so the analysis rules tuned on #201-254 are tested on
changes they have not seen. Branches are created in the local OmniCommerce git repo only.
"""
import argparse, json, re, subprocess, sys
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("--repo", required=True)
ap.add_argument("--golden", default=str(Path(__file__).resolve().parents[2] / "data/omnicommerce/golden/pr.jsonl"))
ARGS = ap.parse_args()
REPO = Path(ARGS.repo)
GIT = ["git", "-c", "user.name=OmniCommerce Dev", "-c", "user.email=dev@omnicommerce.example"]
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from app.services.impact_oracle import classify, load_ground_truth  # noqa: E402


def sh(*a):
    return subprocess.run(list(a), cwd=REPO, check=True, capture_output=True, text=True).stdout


def sub(path, old, new):
    p = REPO / path; t = p.read_text(); assert old in t, (path, old); p.write_text(t.replace(old, new, 1))


def schema(path, fn):
    p = REPO / path; d = json.loads(p.read_text()); fn(d); p.write_text(json.dumps(d, indent=2) + "\n")


def write(path, text):
    p = REPO / path; p.parent.mkdir(parents=True, exist_ok=True); p.write_text(text)


FRAUD, SEARCH, RECO, LOYAL = ("services/fraud-detection-service/main.py", "services/search-service/main.go",
                              "services/recommendation-service/main.py", "services/loyalty-service/Program.cs")
CASES = [
    ("Fraud: drop `id` from GET assessment response", lambda: sub(FRAUD, '"id": entity_id, "status"', '"status"')),
    ("Search: add relevance `score` to GET response", lambda: sub(SEARCH, '"status":"FOUND"})', '"status":"FOUND","score":1.0})')),
    ("Search: move GET by id to /api/v2", lambda: sub(SEARCH, 'r.GET("/api/v1/search/:id"', 'r.GET("/api/v2/search/:id"')),
    ("Recommendation: reject commands without user_id", lambda: sub(RECO, "def execute(command: Command):\n",
        'def execute(command: Command):\n    if "user_id" not in command.payload:\n        raise HTTPException(status_code=400, detail="user_id missing")\n')),
    ("Loyalty: rename `status` to `tier` in GET response", lambda: sub(LOYAL, 'id, status = "FOUND"', 'id, tier = "FOUND"')),
    ("ShipmentCreated: remove trackingNumber", lambda: schema("contracts/events/ShipmentCreated.json", lambda d: d["properties"].pop("trackingNumber"))),
    ("ShipmentCreated: add estimatedDelivery", lambda: schema("contracts/events/ShipmentCreated.json",
        lambda d: d["properties"].__setitem__("estimatedDelivery", {"type": "string"}))),
    ("PaymentAuthorized: require amount", lambda: schema("contracts/events/PaymentAuthorized.json", lambda d: d["required"].append("amount"))),
    ("Fraud DB: drop reason_codes", lambda: write("database/postgresql/migrations/fraud-detection-service/V2__drop_reason_codes.sql",
        "ALTER TABLE fraud_assessments DROP COLUMN reason_codes;\n")),
    ("Fraud DB: index on order_id", lambda: write("database/postgresql/migrations/fraud-detection-service/V2__order_idx.sql",
        "CREATE INDEX IF NOT EXISTS ix_fraud_order ON fraud_assessments (order_id);\n")),
    ("Order: expose prometheus endpoint", lambda: sub("services/order-service/src/main/resources/application.properties",
        "include=health,info", "include=health,info,prometheus")),
    ("Loyalty: document tier rules", lambda: (REPO / "services/loyalty-service/README.md").open("a").write("\n## Tier rules\nGold after 10 orders.\n")),
    ("Recommendation: add `reason` to GET response + docs", lambda: (sub(RECO, '"id": entity_id, "status": "FOUND"}', '"id": entity_id, "status": "FOUND", "reason": "popular"}'),
        (REPO / "services/recommendation-service/README.md").open("a").write("\nGET now returns `reason`.\n"))),
    ("Fraud: extract scoring helper (internal)", lambda: sub(FRAUD, "@app.get(\"/health\")", "def _normalise(score: float) -> float:\n    return max(0.0, min(1.0, score))\n\n@app.get(\"/health\")")),
]


def main():
    truth = load_ground_truth(lambda p: (REPO / p).read_text(), lambda: sh("git", "ls-files").splitlines())
    sh("git", "checkout", "-q", "main")
    for b in sh("git", "branch", "--list", "pr/3*").split():
        if b != "*" and 301 <= int(b.split("/")[1].split("-")[0]) < 301 + len(CASES):
            sh("git", "branch", "-D", b)
    out = []
    for i, (title, edit) in enumerate(CASES):
        n = 301 + i
        branch = f"pr/{n}-" + re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40]
        sh("git", "checkout", "-q", "-b", branch, "main"); edit()
        sh(*GIT, "add", "-A"); sh(*GIT, "commit", "-qm", title)
        files = []
        for name in sh("git", "diff", "--name-only", "main...HEAD").split():
            item = {"filename": name, "patch": sh("git", "diff", "main...HEAD", "--", name)}
            if name.startswith("contracts/events/"):
                item["base"] = sh("git", "show", f"main:{name}"); item["head"] = (REPO / name).read_text()
            files.append(item)
        sh("git", "checkout", "-q", "main")
        g = classify(files, truth)
        out.append({"id": f"omni-pr-{n}", "dataset": "omnicommerce", "suite": "pr", "split": "holdout", "category": "holdout:" + "+".join(sorted(set(g["change_kinds"]))),
                    "repository": "omni-git/omnicommerce", "pr": n, "branch": branch, "title": title, "files": [f["filename"] for f in files],
                    "expected": {k: g[k] for k in ("changed_services", "impacted_services", "breaking", "blocked", "risk_band", "must_mention")}})
        print(n, title, "→", g["risk_band"], "blocked" if g["blocked"] else "", g["impacted_services"])
    golden = Path(ARGS.golden)
    keep = [l for l in golden.read_text().splitlines() if l.strip() and not (json.loads(l).get("split") == "holdout" and 301 <= json.loads(l)["pr"] < 301 + len(CASES))]
    golden.write_text("\n".join(keep + [json.dumps(o) for o in out]) + "\n")
    print(f"{len(out)} held-out PR cases appended to {golden}")


main()
