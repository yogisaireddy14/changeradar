"""Upload the knowledge evaluation corpus (Markdown, PDF, DOCX) and compare retrieval strategies.

    python scripts/run_knowledge_evaluation.py --api http://127.0.0.1:8000/api/v1 [--top-k 3]

Uses POST /knowledge/documents/upload for every file and POST /knowledge/evaluate/compare for
vector / BM25 / hybrid RRF / hybrid RRF + reranking. Results are stored as evaluation runs and printed.
Reranking uses the server's RAG_RERANKER_PROVIDER (cross_encoder or lexical).
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1] / "data" / "knowledge_eval"
TYPES = {"inc-": "incident", "runbook-": "runbook", "architecture-": "architecture", "adr-": "architecture", "postmortem-": "incident"}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--api", default="http://127.0.0.1:8000/api/v1")
    parser.add_argument("--top-k", type=int, default=3)
    args = parser.parse_args()
    client = httpx.Client(base_url=args.api, timeout=300)
    for path in sorted((ROOT / "docs").iterdir()):
        source_type = next((t for prefix, t in TYPES.items() if path.name.startswith(prefix)), "document")
        r = client.post("/knowledge/documents/upload", files={"file": (path.name, path.read_bytes())},
                        data={"source_type": source_type, "document_id": path.stem})
        r.raise_for_status()
        body = r.json()
        print(f"ingested {path.name:42} {body['metadata'].get('file_type'):5} chunks={body['chunks']} status={body['status']}")
    cases = json.loads((ROOT / "cases.json").read_text())["cases"]
    result = client.post("/knowledge/evaluate/compare", json={"cases": cases, "top_k": args.top_k}).json()["strategies"]
    print(f"\n{'strategy':22} {'hit@k':>7} {'MRR':>7} {'recall@k':>9} {'precision@k':>12}")
    for name, m in result.items():
        print(f"{name:22} {m['hit_rate_at_k']:7.3f} {m['mrr_at_k']:7.3f} {m['recall_at_k']:9.3f} {m['precision_at_k']:12.3f}")
    first = next(iter(result.values()))["strategy"]
    print(f"\ncases={len(cases)} top_k={args.top_k} embedding={first['embedding_provider']}:{first['embedding_model']}")


if __name__ == "__main__":
    main()
