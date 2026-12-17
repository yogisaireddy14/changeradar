"""Document loaders: text/Markdown/code, PDF (pypdf) and DOCX (python-docx). All pure Python, no external service."""
from __future__ import annotations

import io
from pathlib import Path, PurePosixPath

from langchain_community.document_loaders import TextLoader

TEXT_EXTENSIONS = {".md", ".markdown", ".txt", ".rst", ".log", ".py", ".java", ".js", ".jsx", ".ts", ".tsx", ".go", ".cs",
                   ".kt", ".rb", ".php", ".sql", ".yaml", ".yml", ".json", ".xml", ".properties", ".toml"}
SUPPORTED_EXTENSIONS = TEXT_EXTENSIONS | {".pdf", ".docx"}
MAX_UPLOAD_BYTES = 20 * 1024 * 1024


class UnsupportedDocument(ValueError):
    pass


def load_text_file(path: str):
    file_path = Path(path)
    if not file_path.is_file():
        raise FileNotFoundError(path)
    return TextLoader(str(file_path), encoding="utf-8").load()


def extract_text(filename: str, data: bytes) -> tuple[str, dict]:
    """Return (text, metadata) for an uploaded file. Validates type by extension and content signature."""
    ext = PurePosixPath(filename).suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise UnsupportedDocument(f"Unsupported file type '{ext or '(none)'}'. Supported: {', '.join(sorted(SUPPORTED_EXTENSIONS))}")
    if not data:
        raise UnsupportedDocument("The file is empty.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise UnsupportedDocument("The file exceeds the 20 MB upload limit.")
    if ext == ".pdf":
        if not data.startswith(b"%PDF-"):
            raise UnsupportedDocument("The file has a .pdf extension but is not a PDF.")
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data))
        pages = [(page.extract_text() or "").strip() for page in reader.pages]
        text = "\n\n".join(f"[page {i}]\n{p}" for i, p in enumerate(pages, 1) if p)
        if not text.strip():
            raise UnsupportedDocument("No extractable text in the PDF (scanned image PDFs need OCR, which is not enabled).")
        return text, {"file_type": "pdf", "pages": len(pages), "filename": filename}
    if ext == ".docx":
        if not data.startswith(b"PK"):
            raise UnsupportedDocument("The file has a .docx extension but is not a DOCX (zip) document.")
        from docx import Document
        doc = Document(io.BytesIO(data))
        parts = []
        for para in doc.paragraphs:
            if para.text.strip():
                style = (para.style.name or "").lower() if para.style is not None else ""
                parts.append(("# " if style.startswith("heading") else "") + para.text.strip())
        for table in doc.tables:
            for row in table.rows:
                cells = [c.text.strip() for c in row.cells]
                if any(cells):
                    parts.append(" | ".join(cells))
        text = "\n".join(parts)
        if not text.strip():
            raise UnsupportedDocument("No text found in the DOCX document.")
        return text, {"file_type": "docx", "paragraphs": len(doc.paragraphs), "tables": len(doc.tables), "filename": filename}
    if b"\x00" in data[:4096]:
        raise UnsupportedDocument("Binary content detected in a text file.")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")
    return text.replace("\r\n", "\n"), {"file_type": ext.lstrip("."), "filename": filename}
