"""Store an extracted document, classify its role, and guard against duplicate evidence."""
import hashlib
import re
import threading
from pathlib import Path

from . import db, extraction

PRIMARY_HINTS = ("invoice", "bill", "meter", "register", "log", "statement", "receipt", "ledger")
REFERENCE_HINTS = ("readme", "database", "demo_script", "real_documents", "changelog")
GUIDANCE_NAME_HINTS = ("background-material", "background_material", "guidance", "handbook", "manual", "taxonomy", "protocol")
GUIDANCE_TEXT_RE = re.compile(
    r"(?:background material on sustainability|guidance note on|gri universal standards|"
    r"ifrs s1 general requirements|esrs 1 general requirements|institute of chartered accountants)",
    re.I | re.S,
)
COMPANY_FILING_RE = re.compile(
    r"(?:\b[LU]\d{5}[A-Z]{2}\d{4}[A-Z]{3}\d{6}\b|name of the listed entity\s+[A-Za-z0-9]{2,}|"
    r"sustainability report\s+fy|business responsibility and sustainability report\s+for\s+fy)",
    re.I,
)

_sha_locks = {}
_sha_guard = threading.Lock()


def _lock_for(sha):
    with _sha_guard:
        return _sha_locks.setdefault(sha, threading.Lock())


def classify_role(name, suffix, blocks, explicit_role=None):
    """Separate company evidence from framework manuals and repo reference files."""
    if explicit_role in ("company_evidence", "framework_guidance", "reference_doc"):
        return explicit_role
    low = name.lower()
    if suffix == ".md" or any(h in low for h in REFERENCE_HINTS):
        return "reference_doc"
    if any(h in low for h in GUIDANCE_NAME_HINTS):
        return "framework_guidance"
    sample = "\n".join(b.text for b in blocks[:10])[:12000]
    if COMPANY_FILING_RE.search(sample):
        return "company_evidence"
    if GUIDANCE_TEXT_RE.search(sample):
        return "framework_guidance"
    return "company_evidence"


def reprocess(doc_id, path):
    """Re-run extraction on an existing document record without changing its document ID or lineage."""
    doc = db.one("SELECT * FROM documents WHERE id=?", (doc_id,))
    if not doc:
        raise ValueError(f"document {doc_id} not found")
    blocks, facts, warnings = extraction.extract(path)
    suffix = Path(path).suffix.lower()
    role = classify_role(doc["name"], suffix, blocks, doc.get("doc_role"))
    if role != "company_evidence":
        facts = []
        warnings.append(f"classified as {role}: numeric examples excluded from company metrics")
    db.run("DELETE FROM facts WHERE document_id=?", (doc_id,))
    db.run("DELETE FROM chunks WHERE document_id=?", (doc_id,))
    chunk_ids = [db.insert("chunks", document_id=doc_id, locator=b.locator, text=b.text) for b in blocks]
    for fact in facts:
        block = fact.pop("block")
        fact.pop("source_text")
        db.insert("facts", document_id=doc_id, chunk_id=chunk_ids[block], **fact)
    db.run("UPDATE documents SET doc_role=?, warnings=? WHERE id=?", (role, warnings if isinstance(warnings, str) else __import__("json").dumps(warnings), doc_id))
    return {"document_id": doc_id, "name": doc["name"], "doc_role": role, "facts": len(facts), "chunks": len(chunk_ids), "warnings": warnings}


def ingest(path, name=None, source_type=None, url="", published="", doc_role=None):
    name = name or Path(path).name
    suffix = Path(path).suffix.lower()
    sha = hashlib.sha256(Path(path).read_bytes()).hexdigest()
    with _lock_for(sha):
        existing = db.one("SELECT id, name, doc_role FROM documents WHERE sha256=? AND duplicate_of IS NULL", (sha,))
        if existing:
            warn = f"duplicate of '{existing['name']}' (#{existing['id']}): skipped re-extraction and not counted as independent evidence"
            return {
                "document_id": existing["id"],
                "name": name,
                "doc_role": existing.get("doc_role") or "company_evidence",
                "facts": 0,
                "chunks": 0,
                "warnings": [warn],
                "duplicate_of": existing["id"],
                "duplicate": True,
            }
        if source_type in ("framework_guidance", "reference_doc"):
            doc_role = source_type
            source_type = "secondary"
        if source_type not in ("primary", "secondary"):
            source_type = "primary" if any(h in name.lower() for h in PRIMARY_HINTS) else "secondary"
        blocks, facts, warnings = extraction.extract(path)
        role = classify_role(name, suffix, blocks, doc_role)
        if role != "company_evidence":
            facts = []
            warnings.append(f"classified as {role}: numeric examples excluded from company metrics and RAG answers")
        doc_id = db.insert(
            "documents",
            name=name,
            kind=suffix.lstrip("."),
            sha256=sha,
            source_type=source_type,
            doc_role=role,
            url=url,
            published=published,
            retrieved_at=db.now(),
            duplicate_of=None,
            warnings=warnings,
        )
        chunk_ids = [db.insert("chunks", document_id=doc_id, locator=b.locator, text=b.text) for b in blocks]
        for fact in facts:
            block = fact.pop("block")
            fact.pop("source_text")
            db.insert("facts", document_id=doc_id, chunk_id=chunk_ids[block], **fact)
        return {
            "document_id": doc_id,
            "name": name,
            "doc_role": role,
            "facts": len(facts),
            "chunks": len(chunk_ids),
            "warnings": warnings,
            "duplicate_of": None,
            "duplicate": False,
        }
