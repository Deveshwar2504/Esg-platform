"""Polite web access: robots.txt, per-host rate limit, pagination, JavaScript fallback."""
import ipaddress
import os
import re
import socket
import time
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup

AGENT = "ESGResearchBot/1.0"
DELAY = float(os.getenv("SCRAPE_DELAY_SECONDS", "2"))
MAX_BYTES = 20_000_000
_last_hit, _robots = {}, {}


def safe_url(url):
    """Only public http(s) hosts, so a submitted URL cannot reach the server's own network."""
    parts = urlparse(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return False
    try:
        return all(ipaddress.ip_address(info[4][0]).is_global
                   for info in socket.getaddrinfo(parts.hostname, None))
    except (socket.gaierror, ValueError):
        return False


def get(url):
    for _ in range(5):                      # check every redirect hop
        if not safe_url(url):
            raise ValueError("blocked: not a public http(s) address")
        host = urlparse(url).netloc
        wait = DELAY - (time.time() - _last_hit.get(host, 0))
        if wait > 0:
            time.sleep(wait)
        _last_hit[host] = time.time()
        response = requests.get(url, headers={"User-Agent": AGENT}, timeout=30, allow_redirects=False, stream=True)
        if response.is_redirect:
            url = urljoin(url, response.headers["location"])
            continue
        body = response.raw.read(MAX_BYTES + 1, decode_content=True)
        if len(body) > MAX_BYTES:
            raise ValueError("response larger than 20 MB")
        response._content = body
        return response
    raise ValueError("too many redirects")


def allowed(url):
    root = "{0.scheme}://{0.netloc}".format(urlparse(url))
    if root not in _robots:
        parser = RobotFileParser()
        try:
            response = get(root + "/robots.txt")
            if response.status_code >= 500:
                parser.disallow_all = True
            else:
                parser.parse(response.text.splitlines() if response.status_code == 200 else [])
        except Exception:
            parser.disallow_all = True      # if robots.txt cannot be read, do not crawl
        _robots[root] = parser
    return _robots[root].can_fetch(AGENT, url)


def render(url):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(user_agent=AGENT)
        page.route("**/*", lambda route: route.continue_() if safe_url(route.request.url) else route.abort())
        page.goto(url, wait_until="networkidle", timeout=30000)
        html = page.content()
        browser.close()
    return html


def scrape(url, max_pages=3):
    """Return a list of pages: {url, title, published, text, rendered} or {url, error}."""
    pages, seen = [], set()
    while url and url not in seen and len(pages) < max_pages:
        seen.add(url)
        try:
            if not allowed(url):
                pages.append({"url": url, "error": "disallowed by robots.txt"})
                break
            response = get(url)
            response.raise_for_status()
            if "pdf" in response.headers.get("content-type", "") or url.lower().endswith(".pdf"):
                pages.append({"url": url, "pdf": response.content, "title": url.rsplit("/", 1)[-1], "published": ""})
                break
            html, rendered = response.text, False
            soup = BeautifulSoup(html, "html.parser")
            if len(soup.get_text(strip=True)) < 300 and soup.find("script"):
                soup, rendered = BeautifulSoup(render(url), "html.parser"), True
            published = soup.find("meta", attrs={"property": "article:published_time"})
            nxt = soup.find(["a", "link"], rel="next") or soup.find("a", string=re.compile(r"^\s*next\b", re.I))
            for tag in soup(["script", "style", "nav", "footer"]):
                tag.decompose()
            pages.append({"url": url, "title": soup.title.get_text(strip=True) if soup.title else url,
                          "published": published.get("content", "") if published else "",
                          "text": soup.get_text("\n", strip=True), "rendered": rendered})
            url = urljoin(url, nxt["href"]) if nxt and nxt.get("href") else None
        except Exception as exc:
            pages.append({"url": url, "error": f"{type(exc).__name__}: {exc}"})
            break
    return pages


def search(query, limit=5):
    """Web search through Tavily or Brave. Returns None when neither key is configured."""
    if os.getenv("TAVILY_API_KEY"):
        r = requests.post("https://api.tavily.com/search", timeout=30,
                          headers={"Authorization": f"Bearer {os.environ['TAVILY_API_KEY']}"},
                          json={"query": query, "max_results": limit})
        r.raise_for_status()
        return [{"url": x["url"], "title": x.get("title", "")} for x in r.json()["results"]]
    if os.getenv("BRAVE_API_KEY"):
        r = requests.get("https://api.search.brave.com/res/v1/web/search", timeout=30,
                         headers={"X-Subscription-Token": os.environ["BRAVE_API_KEY"]},
                         params={"q": query, "count": limit})
        r.raise_for_status()
        return [{"url": x["url"], "title": x.get("title", "")} for x in r.json()["web"]["results"]]
    return None
