"""Move existing OmniCommerce PRs #4 and #10 from test to their repository application."""
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

root = Path(__file__).resolve().parents[1]
db = sqlite3.connect(root / "data/changeradar.db", timeout=30)
db.row_factory = sqlite3.Row
source = "bd08238e-209c-4885-b24a-878f03619439"
target = "9081a80f-5263-4f48-9ac1-452ccda7ff46"
analyses = {"523ba960-2503-49e5-b6aa-ee1202832a50": 4, "a08f4fc4-14c7-4af6-afd6-0165b55c2efc": 10}
backup = root / "data" / ("before-omnicommerce-pr-move-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + ".sqlite")
with sqlite3.connect(backup) as out:
    db.backup(out)
print("Database backup:", backup.name)
try:
    db.execute("BEGIN IMMEDIATE")
    orgs = db.execute("SELECT organization_id FROM applications WHERE id IN (?,?)", (source, target)).fetchall()
    assert len(orgs) == 2 and orgs[0][0] and orgs[0][0] == orgs[1][0]
    pairs = db.execute("""SELECT a.id,b.id FROM digital_twin_components a JOIN digital_twin_components b
        ON a.path=b.path AND a.component_type=b.component_type
        WHERE a.application_id=? AND b.application_id=?""", (source, target)).fetchall()
    mapping = dict(pairs)
    assert len(pairs) == len(mapping) == 22 and len(set(mapping.values())) == 22
    for analysis_id, number in analyses.items():
        row = db.execute("""SELECT a.change_record_id,c.application_id FROM change_intelligence_analyses a
            JOIN change_records c ON c.id=a.change_record_id
            WHERE a.id=? AND a.repository=? AND a.external_number=?""",
            (analysis_id, "yogisaireddy14/omnicommerce-pr76", number)).fetchone()
        assert row and row["application_id"] == source
        for table in ("risk_assessments", "release_intelligence_runs", "generated_documents"):
            assert db.execute(f"SELECT count(*) FROM {table} WHERE change_analysis_id=?", (analysis_id,)).fetchone()[0] == 0, f"Unexpected linked {table}"
        for table, where, args in [
            ("change_intelligence_analyses", "id=?", (analysis_id,)),
            ("tasks", "source_kind=? AND source_id=?", ("release_plan", analysis_id)),
        ]:
            columns = [r["name"] for r in db.execute(f"PRAGMA table_info({table})") if r["type"].upper() in ("JSON", "TEXT")]
            for item in db.execute(f"SELECT * FROM {table} WHERE {where}", args).fetchall():
                values = {}
                for column in columns:
                    value = item[column]
                    if isinstance(value, str):
                        for old, new in mapping.items():
                            value = value.replace(old, new)
                        values[column] = value
                db.execute(f"UPDATE {table} SET " + ", ".join(f"{k}=?" for k in values) + " WHERE id=?", [*values.values(), item["id"]])
        db.execute("UPDATE change_records SET application_id=? WHERE id=?", (target, row["change_record_id"]))
        db.execute("UPDATE tasks SET application_id=? WHERE application_id=? AND source_kind=? AND source_id=?",
                   (target, source, "release_plan", analysis_id))
    db.commit()
    print("Moved PR #4 and PR #10 and their linked tasks.")
except BaseException:
    db.rollback()
    raise
finally:
    db.close()