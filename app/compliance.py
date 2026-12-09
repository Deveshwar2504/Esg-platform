"""Missing disclosure, insufficient evidence, and non-compliance are distinct outcomes."""
import json
from pathlib import Path

CONFIG = Path(__file__).resolve().parent.parent / "data" / "frameworks.json"


def assess(available, conflicted, frameworks=None, profile=None, low_confidence=None):
    """available: {metric: value} for the period. conflicted: metrics awaiting review.
    low_confidence: optional set of metrics backed only by confidence < 0.65 evidence."""
    config = json.loads(CONFIG.read_text())
    profile = {**config["profile"], **(profile or {})}
    low_confidence = set(low_confidence or ())
    out = []
    for req in config["requirements"]:
        if frameworks and req["framework"] not in frameworks:
            continue
        metric, rule = req["metric"], req.get("rule")
        if req.get("applies_if") and not profile.get(req["applies_if"]):
            status, reason = "not_applicable", f"applies only when {req['applies_if']}"
        elif req["topic"] not in profile["material_topics"]:
            status, reason = "not_material", f"topic '{req['topic']}' was not assessed as material"
        elif metric in conflicted:
            status, reason = "pending_review", "evidence conflicts; a reviewer must decide first"
        elif metric not in available:
            status, reason = "missing_disclosure", "no supporting evidence found (this is not a finding of non-compliance)"
        elif metric in low_confidence:
            value = available[metric]
            status = "insufficient_evidence"
            reason = f"extracted {value:g} at low confidence (< 0.65); primary verification needed"
        else:
            value = available[metric]
            ok = rule is None or (value >= rule["value"] if rule["op"] == ">=" else value <= rule["value"])
            status = "disclosed" if ok else "non_compliance"
            reason = f"reported {value:g}" + (f"; rule: {rule['op']} {rule['value']} ({rule['basis']})" if rule else "")
        out.append({"framework": req["framework"], "code": req["code"], "title": req["title"],
                    "status": status, "reason": reason})
    return out
