"""Upload the generated OmniCommerce knowledge base to a ChangeRadar application.

    python ingest_knowledge.py --api http://127.0.0.1:8000/api/v1 --application <id> [--token <api token>] [--email .. --password ..]
"""
import argparse
import json
from pathlib import Path

import httpx

KB = Path(__file__).resolve().parents[2] / "data" / "omnicommerce" / "knowledge"
SOURCE_TYPE = {"architecture": "architecture", "source-code": "code", "api": "document", "incidents": "incident", "pull-requests": "document",
               "testing": "document", "operations": "runbook", "database": "document"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", required=True)
    ap.add_argument("--application", required=True)
    ap.add_argument("--token")
    ap.add_argument("--email")
    ap.add_argument("--password")
    a = ap.parse_args()
    c = httpx.Client(base_url=a.api, timeout=300, headers={"X-Requested-With": "ChangeRadar", **({"Authorization": f"Bearer {a.token}"} if a.token else {})})
    if a.email:
        c.post("/auth/login", json={"email": a.email, "password": a.password}).raise_for_status()
    index = json.loads((KB / "index.json").read_text())
    chunks, failed = 0, []
    for d in index:
        path = KB / d["file"]
        r = c.post("/knowledge/documents/upload", files={"file": (path.name, path.read_bytes())},
                   data={"document_id": d["id"], "title": d["title"], "source_type": SOURCE_TYPE[d["category"]], "application_id": a.application, "category": d["category"]})
        if r.status_code != 200:
            failed.append((d["id"], r.status_code, r.text[:120]))
            continue
        chunks += r.json().get("chunks", 0)
    print(f"ingested {len(index) - len(failed)}/{len(index)} documents, {chunks} chunks; failed: {failed[:5]}")


if __name__ == "__main__":
    main()
