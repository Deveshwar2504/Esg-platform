"""Agent 1: Orchestrator Agent — validates inputs, opens the workflow run, and checks available evidence."""
from .. import db, llm
from .registry import agent


@agent(
    "orchestrator",
    "Checks the request and the inputs available, and opens the run",
    {"objective": "str"},
    {"documents": "int", "questions": "int"},
    ["database"],
)
def orchestrator(ctx):
    """Validate that uploaded documents, URLs, or web search are available before planning."""
    docs = db.query(
        "SELECT id FROM documents WHERE duplicate_of IS NULL "
        "AND COALESCE(doc_role, 'company_evidence')='company_evidence'"
    )
    questions = ctx.params.get("questions", [])
    if not docs and not ctx.params.get("urls") and not ctx.params.get("search"):
        raise ValueError("nothing to analyse: upload documents, give URLs or enable web search")
    return {"documents": len(docs), "questions": len(questions), "llm": llm.configured()}
