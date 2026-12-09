"""Agent 6: Document Extraction Agent — summarizes extracted facts and flags low-confidence items."""
import json

from .. import db
from .helpers import load_facts
from .registry import agent


@agent(
    "document_extraction",
    "Summarises extracted facts and flags low-confidence ones",
    {},
    {"documents": "int", "facts": "int", "low_confidence": "list", "warnings": "list"},
    ["pdfplumber", "openpyxl", "python-docx", "tesseract"],
)
def document_extraction(ctx):
    """Audit extracted facts across uploaded documents and surface warnings and low-confidence records."""
    docs = db.query("SELECT * FROM documents")
    facts = load_facts()
    low = [
        {
            "fact_id": f["id"],
            "metric": f["metric"],
            "document": f["document"],
            "locator": f["locator"],
            "confidence": f["confidence"],
        }
        for f in facts
        if f["confidence"] < 0.65
    ]
    warnings = [f"{d['name']}: {w}" for d in docs for w in json.loads(d["warnings"] or "[]")]
    return {"documents": len(docs), "facts": len(facts), "low_confidence": low[:50], "warnings": warnings}
