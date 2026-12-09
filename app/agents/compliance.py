"""Agent 10: Compliance Agent — evaluates applicability, materiality, missing/insufficient disclosures, and rules."""
from .. import compliance, conflicts, db
from .helpers import decisions, latest_year, load_facts
from .registry import agent


@agent(
    "compliance",
    "Separates missing disclosures and insufficient evidence from non-compliance findings",
    {},
    {"summary": "dict"},
    ["framework configuration"],
)
def compliance_agent(ctx):
    """Evaluate disclosures against selected ESG frameworks while separating missing vs non-compliant items."""
    facts = load_facts()
    values, found = conflicts.resolve(facts, decisions(ctx.run_id))
    year = latest_year(facts, ctx.params.get("year"))
    available = {m: v["value"] for (m, y, fac), v in values.items() if y == year and not fac}
    low_conf = {
        m for (m, y, fac), v in values.items()
        if y == year and not fac and v.get("confidence", 1.0) < 0.65
    }
    for c in db.query("SELECT * FROM calculations WHERE run_id=? AND year=? AND facility=''", (ctx.run_id, year)):
        if c["metric"] not in available:
            available[c["metric"]] = c["value"]
            low_conf.discard(c["metric"])
    conflicted = {c["key"][0] for c in found if c["key"][1] == year}
    results = compliance.assess(
        available,
        conflicted,
        ctx.outputs.get("research", {}).get("frameworks"),
        ctx.params.get("profile"),
        low_conf,
    )
    db.run("DELETE FROM compliance WHERE run_id=?", (ctx.run_id,))
    summary = {}
    for r in results:
        db.insert("compliance", run_id=ctx.run_id, **r)
        summary[r["status"]] = summary.get(r["status"], 0) + 1
    return {"summary": summary, "year": year}
