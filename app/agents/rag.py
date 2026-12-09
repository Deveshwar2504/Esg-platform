"""Agent 8: RAG Agent — resolves evidence via hybrid BM25 + LSA retrieval and fills questionnaire answers."""
from .. import conflicts, db
from ..metrics import METRICS, normalise
from ..retrieval import Index
from .helpers import decisions, evidence_of, load_facts, stored_conflicts
from .registry import agent


@agent(
    "rag",
    "Answers each question from evidence, or says why it cannot",
    {},
    {"answered": "int", "missing": "int", "conflict": "int", "needs_review": "int"},
    ["BM25 + LSA hybrid retrieval"],
)
def rag(ctx):
    """Answer mapped metrics from resolved facts and narrative questions from hybrid chunk search."""
    facts = load_facts()
    values, found = conflicts.resolve(facts, decisions(ctx.run_id))
    stored_conflicts(ctx, found)
    blocked = {c["key"] for c in found}
    chunks = db.query(
        "SELECT c.*, d.name AS document, d.source_type FROM chunks c JOIN documents d "
        "ON d.id=c.document_id "
        "WHERE d.duplicate_of IS NULL AND COALESCE(d.doc_role, 'company_evidence')='company_evidence'"
    )
    for c in chunks:
        c["years"] = {f["year"] for f in facts if f["chunk_id"] == c["id"]}
    index = ctx.tool("build_index", Index, chunks)
    db.run("DELETE FROM answers WHERE run_id=?", (ctx.run_id,))
    counts = {"answered": 0, "missing": 0, "conflict": 0, "needs_review": 0}
    for m in ctx.outputs["esg_mapping"]["mappings"]:
        metric, year, facility = m["metric"], m["year"], m["facility"]
        row = dict(
            run_id=ctx.run_id,
            task_id=ctx.task_id,
            qid=m["qid"],
            question=m["question"],
            metric=metric or "",
            year=year or "",
            facility=facility,
            status="missing",
            value="",
            unit="",
            confidence=0.0,
            evidence=[],
            note="no supporting evidence found",
        )
        key = (metric, year, facility)
        if metric and key in blocked:
            row.update(status="conflict", note="sources disagree; see the conflict queue")
        elif metric and key in values:
            v = values[key]
            row.update(
                status="answered",
                value=f"{v['value']:g}",
                unit=METRICS[metric][1],
                confidence=round(v["confidence"] * m["score"], 2),
                evidence=[evidence_of(f) for f in v["facts"][:6]],
                note="sum of facility values" if v.get("aggregated") else f"{v['independent']} independent document(s)",
            )
        elif m["method"] in ("narrative", "unmapped"):
            subject = " ".join(
                w
                for w in normalise(m["question"]).split()
                if w not in {"what", "does", "your", "company", "organisation", "describe", "please", "have", "provide", "there"}
            )
            hits = [
                h
                for h in index.search(subject, top=3, year=year or None, facility=facility or None)
                if h["overlap"] >= 0.5
            ]
            if hits:
                best = hits[0]
                row.update(
                    status="needs_review",
                    value=best["text"][:500],
                    confidence=round(best["overlap"] * 0.6, 2),
                    note="passage found by search; a person must confirm it answers the question",
                    evidence=[
                        {
                            "document": best["document"],
                            "locator": best["locator"],
                            "snippet": best["text"][:300],
                            "source_type": best["source_type"],
                        }
                    ],
                )
        counts[row["status"]] += 1
        db.insert("answers", **row)
    return counts
