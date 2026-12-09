"""Shared database, evidence, conflict, and verification helpers used across the 12 ESG agents."""
import json

from .. import calc, db
from ..extraction import parse_year
from ..metrics import METRICS

FUEL_AND_GRID = calc.FUELS + ["electricity_consumption"]
INPUTS = {
    "scope1_emissions": calc.FUELS,
    "scope2_location_emissions": ["electricity_consumption"],
    "scope2_market_emissions": ["electricity_consumption", "renewable_electricity"],
    "scope3_emissions": calc.SCOPE3,
    "ghg_intensity_revenue": FUEL_AND_GRID + ["revenue"],
    "ghg_intensity_employee": FUEL_AND_GRID + ["total_employees"],
    "women_percentage": ["women_employees", "total_employees"],
}
PIPELINE = [
    "research",
    "web_search",
    "web_scraping",
    "document_extraction",
    "esg_mapping",
    "rag",
    "calculation",
    "compliance",
    "verification",
    "report_generation",
]


def load_facts():
    """Return all extracted facts from non-duplicate company evidence documents."""
    return db.query(
        "SELECT f.*, d.name AS document, d.source_type, d.url FROM facts f "
        "JOIN documents d ON d.id=f.document_id "
        "WHERE d.duplicate_of IS NULL AND COALESCE(d.doc_role, 'company_evidence')='company_evidence'"
    )


def decisions(run_id):
    """Return reviewer-resolved conflict choices {(metric, year, facility): fact_id}."""
    rows = db.query("SELECT * FROM conflicts WHERE run_id=? AND status='resolved'", (run_id,))
    return {(r["metric"], r["year"], r["facility"]): r["chosen_fact"] for r in rows}


def latest_year(facts, requested=None):
    """Pick the requested reporting period or the latest period present in facts."""
    if requested:
        return parse_year(requested) or requested
    years = [f["year"] for f in facts if f["year"].startswith("FY")] or [f["year"] for f in facts if f["year"]]
    return max(years) if years else ""


def evidence_of(fact):
    """Build a traceable evidence citation dictionary for an extracted fact."""
    chunk = db.one("SELECT text FROM chunks WHERE id=?", (fact["chunk_id"],))
    lines = (chunk["text"] if chunk else "").split("\n")
    forms = {fact["raw_value"], fact["raw_value"].removesuffix(".0")}
    plain = lambda s: s.replace(",", "")
    line = next((ln for ln in lines if any(x in plain(ln) for x in forms)), lines[0] if lines else "")
    return {
        "fact_id": fact["id"],
        "document": fact["document"],
        "locator": fact["locator"],
        "snippet": line[:300],
        "source_type": fact["source_type"],
        "url": fact["url"],
        "value": fact["value"],
        "unit": fact["unit"],
        "raw": f"{fact['raw_value']} {fact['raw_unit']}".strip(),
        "basis": fact["basis"],
    }


def stored_conflicts(ctx, found):
    """Replace open conflicts for a run while preserving reviewer-resolved decisions."""
    keep = {
        (r["metric"], r["year"], r["facility"])
        for r in db.query("SELECT * FROM conflicts WHERE run_id=? AND status='resolved'", (ctx.run_id,))
    }
    db.run("DELETE FROM conflicts WHERE run_id=? AND status='open'", (ctx.run_id,))
    for c in found:
        metric, year, facility = c["key"]
        if c["key"] in keep:
            continue
        names = ", ".join(sorted({f["document"] for f in c["facts"]}))
        db.insert(
            "conflicts",
            run_id=ctx.run_id,
            metric=metric,
            year=year,
            facility=facility,
            reason=c["reason"],
            candidates=[evidence_of(f) | {"facility": f["facility"]} for f in c["facts"]],
            status="open",
            request=(
                f"Please provide the primary record (meter reading, invoice or register) for "
                f"{METRICS[metric][0]}, {year or 'unknown period'}{', ' + facility if facility else ''}. "
                f"Sources disagree: {names}."
            ),
        )


def verify_answer(a):
    """True when every cited fact still exists and its value is visible in the cited source text."""
    evidence = json.loads(a["evidence"] or "[]")
    if not evidence:
        return False, "no evidence attached"
    for e in evidence:
        if "fact_id" not in e:
            continue
        fact = db.one("SELECT f.*, c.text FROM facts f JOIN chunks c ON c.id=f.chunk_id WHERE f.id=?", (e["fact_id"],))
        if not fact:
            return False, "cited fact does not exist"
        pages = " ".join(r["text"] for r in db.query("SELECT text FROM chunks WHERE document_id=?", (fact["document_id"],)))
        parts = fact["raw_value"].split("+") if "derived" in fact["locator"] else [fact["raw_value"]]
        for part in parts:  # a derived total is checked part by part
            if part.removesuffix(".0") not in pages.replace(",", ""):
                return False, f"value {part} not found at {e['locator']}"
    if a["calculation_id"] and a["status"] == "answered":
        c = db.one("SELECT * FROM calculations WHERE id=?", (a["calculation_id"],))
        if not c or abs(float(a["value"]) - c["value"]) > 1e-3 * max(abs(c["value"]), 1):
            return False, "calculated value does not match the calculation record"
    return True, ""
