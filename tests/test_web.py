"""Scraper against a small local site: robots.txt, pagination and a JavaScript-rendered page."""
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app import web

PAGES = {
    "/robots.txt": "User-agent: *\nDisallow: /private\n",
    "/page1": "<html><title>One</title><body><p>" + "water " * 80 + "</p><a rel='next' href='/page2'>Next</a></body></html>",
    "/page2": "<html><title>Two</title><body><p>" + "energy " * 80 + "</p></body></html>",
    "/js": "<html><body><div id='x'></div><script>document.getElementById('x').textContent='Scope 1 loaded by script'</script></body></html>",
}


class Site(BaseHTTPRequestHandler):
    def do_GET(self):
        body = PAGES.get(self.path)
        self.send_response(200 if body else 404)
        self.send_header("content-type", "text/html")
        self.end_headers()
        self.wfile.write((body or "").encode())

    def log_message(self, *args):
        pass


@pytest.fixture
def site(monkeypatch):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(web, "safe_url", lambda url: True)   # allow localhost for this test only
    monkeypatch.setattr(web, "DELAY", 0)
    web._robots.clear()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def test_pagination_and_robots(site):
    assert [p["title"] for p in web.scrape(site + "/page1")] == ["One", "Two"]
    assert web.scrape(site + "/private")[0]["error"] == "disallowed by robots.txt"


def test_javascript_page_is_rendered(site):
    page = web.scrape(site + "/js")[0]
    assert page.get("rendered") and "Scope 1 loaded by script" in page["text"], page
