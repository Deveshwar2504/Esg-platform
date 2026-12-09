"""Agent 11: Verification Agent — re-checks every answered item against its cited source and calculations."""
from .. import db
from .helpers import verify_answer
from .registry import agent


@agent(
    "verification",
    "Re-checks each answer against its cited source and calculation",
    {},
    {"checked": "int", "passed": "int", "failures": "list"},
    ["source re-read"],
)
def verification(ctx):
    """Verify every answered questionnaire item against stored source chunks and deterministic calculations."""
    answered = db.query("SELECT * FROM answers WHERE run_id=? AND status='answered'", (ctx.run_id,))
    failures = []
    for a in answered:
        ok, why = verify_answer(a)
        if not ok:
            failures.append({"qid": a["qid"], "reason": why})
            db.run("UPDATE answers SET status='needs_review', note=? WHERE id=?", (f"failed verification: {why}", a["id"]))
    return {"checked": len(answered), "passed": len(answered) - len(failures), "failures": failures}
