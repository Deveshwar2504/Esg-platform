"""Agent 9: Calculation Agent — deterministic Scope 1/2/3 emissions and intensity KPI engine."""
import json

from .. import calc, conflicts, db
from .helpers import INPUTS, decisions, evidence_of, load_facts, stored_conflicts
from .registry import agent


@agent(
    "calculation",
    "Deterministic emissions and KPI calculations with versioned factors",
    {},
    {"calculations": "list"},
    ["emission factor table", "unit conversion"],
)
def calculation(ctx):
    """Compute emissions and KPIs deterministically and backfill missing questionnaire answers."""
    facts = load_facts()
    values, found = conflicts.resolve(facts, decisions(ctx.run_id))
    stored_conflicts(ctx, found)
    db.run("DELETE FROM calculations WHERE run_id=?", (ctx.run_id,))
    done = []
    scopes = {(year, facility) for _, year, facility in values if year}
    for year, facility in sorted(scopes):
        available = {
            m: (v["value"], [f["id"] for f in v["facts"]])
            for (m, y, fac), v in values.items()
            if y == year and fac == facility
        }
        disputed = {c["key"][0] for c in found if c["key"][1:] == (year, facility)}
        for c in ctx.tool("calculate", calc.calculate, year, available):
            if disputed & set(INPUTS.get(c["metric"], [])):
                continue  # an input is disputed: no partial or one-sided total
            cid = db.insert("calculations", run_id=ctx.run_id, year=year, facility=facility, **c)
            done.append(
                {
                    "id": cid,
                    "metric": c["metric"],
                    "year": year,
                    "facility": facility,
                    "value": c["value"],
                    "unit": c["unit"],
                }
            )
            reported = available.get(c["metric"])
            if reported and not conflicts.close(reported[0], c["value"]):
                done[-1]["differs_from_reported"] = reported[0]
    # fill questions that have no reported figure with the calculated one; flag disagreements
    for c in done:
        for a in db.query(
            "SELECT * FROM answers WHERE run_id=? AND metric=? AND year=? AND facility=?",
            (ctx.run_id, c["metric"], c["year"], c["facility"]),
        ):
            full = db.one("SELECT * FROM calculations WHERE id=?", (c["id"],))
            if a["status"] == "missing":
                ids = [i for x in json.loads(full["inputs"]) for i in x.get("fact_ids", [])]
                evidence = [evidence_of(f) for f in facts if f["id"] in ids]
                db.run(
                    "UPDATE answers SET status='answered', value=?, unit=?, confidence=0.85, evidence=?, "
                    "calculation_id=?, note=? WHERE id=?",
                    (
                        f"{c['value']:g}",
                        c["unit"],
                        json.dumps(evidence),
                        c["id"],
                        f"calculated: {full['formula']}",
                        a["id"],
                    ),
                )
            elif "differs_from_reported" in c and c["metric"] != "scope3_emissions":
                db.run(
                    "UPDATE answers SET status='needs_review', calculation_id=?, note=? WHERE id=?",
                    (c["id"], f"reported {c['differs_from_reported']:g} but activity data gives {c['value']:g}", a["id"]),
                )
    return {"calculations": done}
