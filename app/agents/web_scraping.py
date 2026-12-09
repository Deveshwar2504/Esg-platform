"""Agent 5: Web Scraping Agent — fetches public web pages/PDFs respecting robots.txt and rate limits."""
import tempfile
from pathlib import Path

from .. import db, ingest, web
from .registry import agent


@agent(
    "web_scraping",
    "Reads pages while respecting robots.txt and rate limits",
    {"urls": "list"},
    {"pages": "list"},
    ["requests", "playwright", "robots.txt"],
)
def web_scraping(ctx):
    """Fetch user-supplied and search-discovered URLs and ingest them as secondary evidence."""
    urls = list(ctx.params.get("urls", []))
    urls += [r["url"] for r in ctx.outputs.get("web_search", {}).get("results", [])]
    report = []
    for url in urls[:6]:
        for page in ctx.tool("scrape", web.scrape, url):
            if page.get("error"):
                report.append({"url": page["url"], "error": page["error"]})
                continue
            suffix = ".pdf" if "pdf" in page else ".txt"
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / f"page{suffix}"
                path.write_bytes(page["pdf"] if "pdf" in page else page["text"].encode())
                saved = ctx.tool(
                    "extract",
                    ingest.ingest,
                    path,
                    name=(page["title"] or page["url"])[:150],
                    source_type="secondary",
                    url=page["url"],
                    published=page["published"],
                )
            report.append(
                {
                    "url": page["url"],
                    "facts": saved["facts"],
                    "retrieved_at": db.now(),
                    "published": page["published"],
                }
            )
    return {"pages": report}
