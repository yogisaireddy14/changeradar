"""One-time migration of the existing PR #3 and its generated knowledge."""
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import chromadb

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "data" / "changeradar.db"
SOURCE = "bd08238e-209c-4885-b24a-878f03619439"
TARGET = "9081a80f-5263-4f48-9ac1-452ccda7ff46"
ANALYSIS = "7059de67-848b-4c85-b098-28c9e91cb764"
CHANGE = "57af324f-0868-4932-9126-05eac252d924"
DOCS = ["generated-a9521924-4cd0-4d7f-a0bc-69c543b429ee",
        "generated-report-8df35f0a0a728f138dfb200ecfa3552f62c1a4c3c71def4091adbe714155511a"]
db = sqlite3.connect(DB, timeout=30)
db.row_factory = sqlite3.Row
db.execute("PRAGMA foreign_keys=ON")
backup = ROOT / "data" / ("before-pr3-reassignment-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + ".sqlite")
with sqlite3.connect(backup) as dest:
    db.backup(dest)
print("Database backup:", backup.name)

client = chromadb.PersistentClient(path=str(ROOT / "data" / "chroma"))
collection = client.get_collection("changeradar_knowledge_hf_minilm_v1")
original_metadata = None
chunk_ids = []
try:
    db.execute("BEGIN IMMEDIATE")
    change = db.execute("SELECT application_id FROM change_records WHERE id=?", (CHANGE,)).fetchone()
    assert change and change["application_id"] == SOURCE, "PR is no longer in the expected source application"
    assert db.execute("SELECT 1 FROM change_intelligence_analyses WHERE id=? AND change_record_id=? AND repository=? AND external_number=3",
                      (ANALYSIS, CHANGE, "yogisaireddy14/omnicommerce-pr76")).fetchone()
    orgs = db.execute("SELECT id, organization_id FROM applications WHERE id IN (?, ?)", (SOURCE, TARGET)).fetchall()
    assert len(orgs) == 2 and orgs[0]["organization_id"] and orgs[0]["organization_id"] == orgs[1]["organization_id"], "Applications must share an organization"

    components = db.execute("""SELECT a.id AS old_id, b.id AS new_id
        FROM digital_twin_components a JOIN digital_twin_components b
        ON a.path=b.path AND a.component_type=b.component_type
        WHERE a.application_id=? AND b.application_id=?""", (SOURCE, TARGET)).fetchall()
    mapping = {r["old_id"]: r["new_id"] for r in components}
    assert len(components) == len(mapping) == 22 and len(set(mapping.values())) == 22, "Component mapping is incomplete or ambiguous"

    placeholders = ",".join("?" for _ in DOCS)
    docs = db.execute(f"SELECT id FROM knowledge_documents WHERE application_id=? AND id IN ({placeholders})", [SOURCE, *DOCS]).fetchall()
    assert len(docs) == len(DOCS), "Expected generated knowledge documents not found"
    chunks = db.execute(f"SELECT id, metadata_json FROM knowledge_chunks WHERE application_id=? AND document_id IN ({placeholders})", [SOURCE, *DOCS]).fetchall()
    assert chunks, "Expected document chunks not found"
    chunk_ids = [r["id"] for r in chunks]
    vector_data = collection.get(ids=chunk_ids, include=["metadatas"])
    assert len(vector_data["ids"]) == len(chunk_ids) and set(vector_data["ids"]) == set(chunk_ids), "Vector chunks missing"
    original_metadata = vector_data["metadatas"]
    assert all(m and m.get("application_id") == SOURCE for m in original_metadata), "Unexpected vector scope"

    def rewrite(row, columns, table):
        updates = {}
        for column in columns:
            val = row[column]
            if not isinstance(val, str):
                continue
            for old, new in mapping.items():
                val = val.replace(old, new)
            updates[column] = val
        if updates:
            sql = ", ".join(f"{key}=?" for key in updates)
            db.execute(f"UPDATE {table} SET {sql} WHERE id=?", [*updates.values(), row["id"]])

    def remap(table, where, args):
        cols = [r["name"] for r in db.execute(f"PRAGMA table_info({table})")
                if r["type"].upper() in ("JSON", "TEXT")]
        for row in db.execute(f"SELECT * FROM {table} WHERE {where}", args).fetchall():
            rewrite(row, cols, table)

    remap("change_intelligence_analyses", "id=?", (ANALYSIS,))
    for table in ("risk_assessments", "release_intelligence_runs", "generated_documents"):
        remap(table, "change_analysis_id=?", (ANALYSIS,))
        db.execute(f"UPDATE {table} SET application_id=? WHERE change_analysis_id=? AND application_id=?", (TARGET, ANALYSIS, SOURCE))
    remap("tasks", "source_kind=? AND source_id=?", ("release_plan", ANALYSIS))
    db.execute("UPDATE tasks SET application_id=? WHERE application_id=? AND source_kind=? AND source_id=?",
               (TARGET, SOURCE, "release_plan", ANALYSIS))
    db.execute("UPDATE change_records SET application_id=? WHERE id=?", (TARGET, CHANGE))
    db.execute(f"UPDATE knowledge_documents SET application_id=? WHERE application_id=? AND id IN ({placeholders})", [TARGET, SOURCE, *DOCS])
    for chunk in chunks:
        meta = json.loads(chunk["metadata_json"] or "{}")
        assert meta.get("application_id") == SOURCE
        meta["application_id"] = TARGET
        db.execute("UPDATE knowledge_chunks SET application_id=?, metadata_json=? WHERE id=?",
                   (TARGET, json.dumps(meta, ensure_ascii=False), chunk["id"]))
    collection.update(ids=vector_data["ids"], metadatas=[{**m, "application_id": TARGET} for m in original_metadata])
    db.commit()
    print("Moved PR #3, its linked records and", len(chunks), "knowledge chunks.")
except BaseException:
    db.rollback()
    if original_metadata is not None:
        collection.update(ids=vector_data["ids"], metadatas=original_metadata)
    raise
finally:
    db.close()