"""Build the binary (PDF/DOCX) part of the knowledge evaluation corpus.

    python scripts/build_knowledge_eval_corpus.py

Writes data/knowledge_eval/docs/postmortem-currency-rollout.pdf and
data/knowledge_eval/docs/adr-007-inventory-reads-orders.docx so PDF/DOCX ingestion is exercised
by the same evaluation as the Markdown documents. The PDF writer is a minimal standard-library
implementation (one page, Helvetica) so no extra dependency is needed to generate fixtures.
"""
from __future__ import annotations

from pathlib import Path

DOCS = Path(__file__).resolve().parents[1] / "data" / "knowledge_eval" / "docs"

PDF_LINES = [
    "Postmortem: currency rollout broke checkout",
    "Services: payment-service (Node.js), order-service (Python).",
    "payment-service started requiring a currency field on POST /api/payments/charge.",
    "order-service was not updated in the same release and kept sending only user_id and amount.",
    "Every checkout failed with HTTP 400 currency is required until payment-service was rolled back.",
    "Lesson: ship the caller change first, or make the new field optional with a default.",
]

DOCX_PARAGRAPHS = [
    ("ADR-007: inventory-service reads the orders table directly", True),
    ("Status: accepted as temporary technical debt.", False),
    ("inventory-service queries pending orders from the orders database table instead of calling order-service.", False),
    ("Consequence: schema changes to the orders table, such as dropping a column, can break inventory reports.", False),
    ("Plan: migrate inventory-service to an order-service API before the next schema migration.", False),
]


def write_pdf(path: Path, lines: list[str]) -> None:
    def esc(s: str) -> str:
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    content = "BT /F1 11 Tf 50 780 Td 14 TL " + " ".join(f"({esc(line)}) Tj T*" for line in lines) + " ET"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(content)} >>\nstream\n{content}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = b"%PDF-1.4\n", []
    for i, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{obj}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    path.write_bytes(out)


def write_docx(path: Path, paragraphs: list[tuple[str, bool]]) -> None:
    from docx import Document
    doc = Document()
    for text, heading in paragraphs:
        doc.add_heading(text, level=1) if heading else doc.add_paragraph(text)
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text, table.cell(0, 1).text = "Owner", "Platform team"
    table.cell(1, 0).text, table.cell(1, 1).text = "Review date", "2027-01-15"
    doc.save(str(path))


if __name__ == "__main__":
    DOCS.mkdir(parents=True, exist_ok=True)
    write_pdf(DOCS / "postmortem-currency-rollout.pdf", PDF_LINES)
    write_docx(DOCS / "adr-007-inventory-reads-orders.docx", DOCX_PARAGRAPHS)
    print("written:", sorted(p.name for p in DOCS.iterdir()))
