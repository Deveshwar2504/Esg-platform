"""Agent 4: Web Search Agent — searches public sustainability pages via Tavily or Brave."""
from .. import web
from .registry import agent


@agent(
    "web_search",
    "Finds candidate sustainability pages",
    {"queries": "list"},
    {"results": "list"},
    ["tavily or brave search API"],
)
def web_search(ctx):
    """Run web search queries and deduplicate candidate URLs."""
    results, note = [], ""
    for q in ctx.outputs["research"]["queries"]:
        found = ctx.tool("search", web.search, q)
        if found is None:
            note = "no search API key configured (TAVILY_API_KEY or BRAVE_API_KEY): search skipped"
            break
        results += [r for r in found if r["url"] not in [x["url"] for x in results]]
    return {"results": results[:6], "note": note}
