"""CI/CD release gate: exits non-zero when ChangeRadar says the PR must not be deployed.

    python scripts/changeradar_gate.py --api https://changeradar.example/api/v1 --application <id> --repository owner/repo --pr 42
Needs CHANGERADAR_TOKEN (scope "api", role engineer) in the environment. Prints the plan summary and blockers.
"""
from __future__ import annotations

import argparse
import os
import sys

import httpx

p = argparse.ArgumentParser()
p.add_argument("--api", required=True)
p.add_argument("--application", required=True)
p.add_argument("--repository", required=True)
p.add_argument("--pr", type=int, required=True)
p.add_argument("--allow-prerequisites", action="store_true", help="pass when only prerequisites (no blockers) remain")
a = p.parse_args()
headers = {"Authorization": f"Bearer {os.environ.get('CHANGERADAR_TOKEN', '')}"}
with httpx.Client(base_url=a.api, headers=headers, timeout=600) as c:
    analyses = [x for x in c.get("/change-intelligence", params={"application_id": a.application}).raise_for_status().json()
                if x["repository"] == a.repository and x["external_number"] == a.pr]
    if not analyses:
        print(f"No ChangeRadar analysis for {a.repository}#{a.pr}; analyse the PR first.")
        sys.exit(2)
    plan = c.get(f"/assistant/deployment-plan/{analyses[0]['id']}").raise_for_status().json()
print(plan["summary"])
for b in plan["blockers"]:
    print(f"BLOCKER: {b['title']} -> {b['fix'][0]}")
for pr in plan["prerequisites"]:
    print(f"PREREQUISITE: {pr['title']}")
ok = plan["decision"] == "ready" or (a.allow_prerequisites and plan["decision"] == "ready_with_prerequisites")
sys.exit(0 if ok else 1)
