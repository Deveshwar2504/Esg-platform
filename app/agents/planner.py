"""Agent 2: Planner Agent — decomposes the ESG objective into an execution plan."""
import re

from .. import llm
from .helpers import PIPELINE
from .registry import agent


@agent(
    "planner",
    "Decides which agents this objective needs, and why",
    {"objective": "str"},
    {"plan": "list", "reasons": "dict"},
    ["llm (optional)"],
)
def planner(ctx):
    """Select the minimal set of pipeline agents required for the user's objective."""
    p = ctx.params
    reasons = {
        "research": "turns the objective into topics and search queries",
        "document_extraction": "checks the extracted facts of every uploaded document",
        "esg_mapping": "maps each question to a metric" if p.get("questions") else "lists the metrics found",
        "rag": "answers questions with cited evidence",
        "calculation": "computes emissions and intensity KPIs",
        "compliance": "assesses framework requirements",
        "verification": "re-checks every answer against its source",
        "report_generation": "writes the report",
    }
    if p.get("search"):
        reasons["web_search"] = "web search was requested"
    if p.get("search") or p.get("urls"):
        reasons["web_scraping"] = "there are web pages to read"
    objective = ctx.params["objective"].lower()
    if not p.get("questions"):
        reasons.pop("rag")
    if re.search(r"\b(only extract|extraction only)\b", objective):
        for name in ("rag", "calculation", "compliance"):
            reasons.pop(name, None)
    advice = llm.ask_json(
        'You plan an ESG analysis. Reply with JSON {"topics": [..], "frameworks": [..]} using only the '
        "frameworks BRSR, GRI, IFRS S1, IFRS S2, ESRS, GHG Protocol.",
        ctx.params["objective"],
        ctx.run_id,
        ctx.task_id,
    ) or {}
    return {
        "plan": [a for a in PIPELINE if a in reasons],
        "reasons": reasons,
        "planner": "llm+rules" if advice else "rules",
        "llm_advice": advice,
    }
