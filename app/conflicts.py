"""Group facts by (metric, year, facility). Agreeing values are merged, disagreeing ones escalate."""
from collections import defaultdict

from .metrics import METRICS

TOLERANCE = 0.005   # 0.5% covers rounding between documents


def close(a, b):
    return abs(a - b) <= TOLERANCE * max(abs(a), abs(b), 1e-9)


def classify(group):
    values = sorted({f["value"] for f in group})
    ratio = values[-1] / values[0] if values[0] else 0
    if any(close(ratio, k) for k in (1000, 3.6, 100000)):
        return "unit mismatch (values differ by a unit conversion factor)"
    if len({f["basis"] for f in group}) > 1:
        return "actual vs estimated figures differ"
    return "values differ for the same period and boundary"


def resolve(facts, chosen=None):
    """Return (values, conflicts).

    values: {(metric, year, facility): {"value", "facts", "confidence", "independent"}}
    chosen: {(metric, year, facility): fact_id} decisions made by a human reviewer.
    """
    chosen = chosen or {}
    groups = defaultdict(list)
    for f in facts:
        groups[(f["metric"], f["year"], f["facility"])].append(f)
    values, conflicts = {}, []
    for key, group in groups.items():
        agree = all(close(f["value"], group[0]["value"]) for f in group)
        if not agree and key not in chosen:
            conflicts.append({"key": key, "reason": classify(group), "facts": group})
            continue
        if key in chosen:
            best = next((f for f in group if f["id"] == chosen[key]), None)
            if best is None:
                best = max(group, key=lambda f: (f["source_type"] == "primary", f["confidence"]))
            group = [f for f in group if close(f["value"], best["value"])]
        else:
            best = max(group, key=lambda f: (f["source_type"] == "primary", f["confidence"]))
        values[key] = {"value": best["value"], "facts": [best] + [f for f in group if f is not best],
                       "confidence": best["confidence"], "independent": len({f["document_id"] for f in group})}

    # boundary check: reported company total against the sum of facility values
    blocked = {c["key"] for c in conflicts}
    by_period = defaultdict(list)
    for (metric, year, facility), v in values.items():
        if facility and METRICS[metric][2] == "sum":
            by_period[(metric, year)].append(v)
    for (metric, year), parts in by_period.items():
        key = (metric, year, "")
        total = sum(p["value"] for p in parts)
        facility_facts = [p["facts"][0] for p in parts]
        if key in values and len(parts) > 1 and not close(values[key]["value"], total) and key not in chosen:
            conflicts.append({"key": key, "facts": values.pop(key)["facts"] + facility_facts,
                              "reason": f"boundary mismatch: reported total differs from facility sum {total:g}"})
        elif key not in values and key not in blocked and not any(
                c["key"][:2] == (metric, year) for c in conflicts):
            values[key] = {"value": round(total, 6), "facts": facility_facts,
                           "confidence": min(p["confidence"] for p in parts), "independent": len(parts),
                           "aggregated": True}
    return values, conflicts
