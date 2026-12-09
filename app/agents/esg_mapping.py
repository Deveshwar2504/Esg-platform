"""Agent 7: ESG Mapping Agent — maps questionnaire items to metrics, periods, and facilities."""
import json

from .. import llm
from ..metrics import METRICS
from ..questionnaire import Mapper, question_scope
from .helpers import latest_year, load_facts
from .registry import agent


@agent(
    "esg_mapping",
    "Maps each questionnaire item to a metric, period and facility",
    {},
    {"mappings": "list", "unmapped": "int"},
    ["tf-idf similarity", "llm (optional)"],
)
def esg_mapping(ctx):
    """Map questionnaire questions to canonical ESG metrics using rules, TF-IDF, and optional LLM."""
    facts = load_facts()
    facilities = sorted({f["facility"] for f in facts if f["facility"]})
    default_year = latest_year(facts, ctx.params.get("year"))
    mapper, mappings = Mapper(), []
    for q in ctx.params.get("questions", []):
        metric, method, score = mapper.map(q["question"])
        year, facility = question_scope(q["question"], facilities)
        mappings.append(
            {
                **q,
                "metric": metric,
                "method": method,
                "score": score,
                "year": year or default_year,
                "facility": facility,
            }
        )
    hard = [m for m in mappings if m["method"] == "unmapped"][:100]
    if hard and llm.configured():
        catalogue = {k: v[0] for k, v in METRICS.items()}
        reply = llm.ask_json(
            "Match each question to one metric id from the list, or null if none fits exactly. "
            'Reply with JSON only: {"<question number>": "<metric id or null>"}.\n' + json.dumps(catalogue),
            "\n".join(f"{i}. {m['question']}" for i, m in enumerate(hard)),
            ctx.run_id,
            ctx.task_id,
        ) or {}
        for i, m in enumerate(hard):
            if reply.get(str(i)) in METRICS:
                m.update(metric=reply[str(i)], method="llm", score=0.7)
    return {"mappings": mappings, "unmapped": sum(m["metric"] is None for m in mappings), "year": default_year}
