"""Agent 3: Research Agent — derives target frameworks, topics, period, and web queries."""
from ..extraction import parse_year
from .registry import agent


@agent(
    "research",
    "Derives frameworks, topics, year and search queries from the objective",
    {"objective": "str"},
    {"queries": "list", "frameworks": "list"},
    ["keyword analysis"],
)
def research(ctx):
    """Identify target ESG frameworks, sustainability topics, reporting period, and search queries."""
    objective = ctx.params["objective"]
    text = objective.lower()
    names = {"BRSR": "brsr", "GRI": "gri", "IFRS S1": "ifrs s1", "IFRS S2": "ifrs s2",
             "ESRS": "esrs", "GHG Protocol": "ghg protocol"}
    frameworks = list(ctx.params.get("frameworks") or [])
    if not frameworks:
        frameworks = [k for k, v in names.items() if v in text]
        if "ifrs" in text and not any(f.startswith("IFRS") for f in frameworks):
            frameworks.extend(["IFRS S1", "IFRS S2"])
        frameworks = frameworks or (ctx.outputs["planner"].get("llm_advice") or {}).get("frameworks", [])
    topics = [t for t in ("emissions", "energy", "water", "waste", "diversity", "safety", "governance") if t in text]
    company = ctx.params.get("company", "")
    year = parse_year(ctx.params.get("year") or objective) or ""
    queries = [f"{company} {t} sustainability report {year}".strip() for t in (topics or ["ESG"])][:3]
    return {"queries": queries, "frameworks": [f for f in frameworks if f in names], "topics": topics, "year": year}
