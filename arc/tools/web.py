"""Web tools: fetch a page as text, and search the web.

Both are real network operations. Search uses DuckDuckGo's HTML endpoint by default
(no API key), with SearXNG as an alternative. Scraping is inherently fragile, so
failures are reported as failures with the reason — never as an empty "success".
"""

from __future__ import annotations

import html as html_module
import re
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from arc.tools.base import Tool, ToolContext, ToolResult, int_prop, object_schema, string_prop
from arc.types import Risk
from arc.util import truncate

_TAG_RE = re.compile(r"<[^>]+>")
_SCRIPT_RE = re.compile(r"<(script|style|noscript|svg)[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
_BLOCK_RE = re.compile(
    r"</?(?:p|div|br|li|tr|h[1-6]|section|article|header|footer|table|ul|ol|blockquote)[^>]*>",
    re.IGNORECASE,
)
_RESULT_LINK_RE = re.compile(
    r'<a[^>]+class="[^"]*result__a[^"]*"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', re.IGNORECASE | re.DOTALL
)
_RESULT_SNIPPET_RE = re.compile(
    r'class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</a>', re.IGNORECASE | re.DOTALL
)


def _strip_html(markup: str) -> str:
    without_scripts = _SCRIPT_RE.sub(" ", markup)
    spaced = _BLOCK_RE.sub("\n", without_scripts)
    text = _TAG_RE.sub(" ", spaced)
    text = html_module.unescape(text)
    lines = [line.strip() for line in text.splitlines()]
    cleaned: list[str] = []
    blank_run = 0
    for line in lines:
        compact = re.sub(r"[ \t]+", " ", line).strip()
        if not compact:
            blank_run += 1
            if blank_run > 1:
                continue
        else:
            blank_run = 0
        cleaned.append(compact)
    return "\n".join(cleaned).strip()


def _title_of(markup: str) -> str:
    match = _TITLE_RE.search(markup)
    return html_module.unescape(_TAG_RE.sub("", match.group(1))).strip() if match else ""


class WebFetchTool(Tool):
    name = "web_fetch"
    summary = "Fetch a URL and return readable text"
    description = (
        "Download an http(s) URL and return its main text with scripts and markup stripped. "
        "Use for documentation, changelogs and articles. JSON responses are returned as-is."
    )
    parameters = object_schema(
        {
            "url": string_prop("Absolute http or https URL."),
            "max_chars": int_prop("Maximum characters of text to return.", minimum=400, maximum=60_000),
            "format": string_prop("Output format.", enum=["text", "html", "raw"], default="text"),
        },
        required=["url"],
    )
    risk = Risk.MEDIUM
    requires = ["network"]
    tags = ["web", "read"]
    timeout_s = 45

    async def run(
        self, ctx: ToolContext, url: str, max_chars: int = 12_000, format: str = "text", **_: Any
    ) -> ToolResult:
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"}:
            return ToolResult.failure(f"only http(s) URLs are supported, got {parsed.scheme or 'none'!r}")
        host = (parsed.hostname or "").lower()
        if not host:
            return ToolResult.failure("URL has no host")
        if host in {h.lower() for h in ctx.settings.web.blocked_hosts}:
            return ToolResult.failure(f"refusing to fetch the cloud-metadata host {host}")

        try:
            import httpx
        except ImportError:
            return ToolResult.failure("httpx is not installed")

        web = ctx.settings.web
        headers = {
            "User-Agent": web.user_agent,
            "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9,fa;q=0.8",
        }
        try:
            async with httpx.AsyncClient(
                timeout=web.timeout_s, follow_redirects=True, headers=headers
            ) as client:
                response = await client.get(url)
        except httpx.HTTPError as exc:
            return ToolResult.failure(f"request failed: {exc}")

        if response.status_code >= 400:
            return ToolResult.failure(
                f"HTTP {response.status_code} for {url}", data={"status": response.status_code}
            )

        raw = response.content
        if len(raw) > web.max_fetch_bytes:
            raw = raw[: web.max_fetch_bytes]
        content_type = response.headers.get("content-type", "")
        encoding = response.encoding or "utf-8"
        try:
            body = raw.decode(encoding, errors="replace")
        except LookupError:
            body = raw.decode("utf-8", errors="replace")

        if "json" in content_type or format == "raw" or format == "html":
            text = truncate(body, max_chars)
            extracted = body
        else:
            title = _title_of(body)
            extracted = _strip_html(body)
            text = truncate(extracted, max_chars)
            if title:
                text = f"# {title}\n\n{text}"

        return ToolResult.success(
            text or "(empty response body)",
            data={
                "url": str(response.url),
                "status": response.status_code,
                "content_type": content_type,
                "bytes": len(raw),
                "truncated": len(extracted) > max_chars,
            },
        )


class WebSearchTool(Tool):
    name = "web_search"
    summary = "Search the web"
    description = (
        "Search the web and return titles, URLs and snippets. Backed by DuckDuckGo's HTML "
        "endpoint unless a SearXNG instance is configured."
    )
    parameters = object_schema(
        {
            "query": string_prop("Search terms."),
            "max_results": int_prop("Number of results.", minimum=1, maximum=25, default=8),
            "region": string_prop("DuckDuckGo region hint, e.g. 'us-en' or 'ir-fa'."),
        },
        required=["query"],
    )
    risk = Risk.MEDIUM
    requires = ["network"]
    tags = ["web", "search"]
    timeout_s = 30

    async def run(
        self, ctx: ToolContext, query: str, max_results: int = 8, region: str = "", **_: Any
    ) -> ToolResult:
        query = query.strip()
        if not query:
            return ToolResult.failure("query is empty")
        web = ctx.settings.web
        if web.search_backend == "searxng":
            results = await _search_searxng(ctx, query, max_results)
        else:
            results = await _search_ddg(ctx, query, max_results, region)
        if isinstance(results, str):
            return ToolResult.failure(results)
        if not results:
            return ToolResult.failure(
                f"no results parsed for {query!r}. The search backend may have changed its markup "
                "or be rate-limiting; try again or fetch a known URL directly."
            )
        lines = [f"{len(results)} result(s) for {query!r}:"]
        for index, item in enumerate(results, start=1):
            lines.append(f"{index}. {item['title']}\n   {item['url']}\n   {item['snippet']}")
        return ToolResult.success(
            "\n".join(lines), data={"query": query, "results": results, "backend": web.search_backend}
        )


async def _search_ddg(ctx: ToolContext, query: str, max_results: int, region: str) -> list[dict[str, str]] | str:
    try:
        import httpx
    except ImportError:
        return "httpx is not installed"
    web = ctx.settings.web
    params = {"q": query}
    if region:
        params["kl"] = region
    headers = {
        "User-Agent": web.user_agent,
        "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "en-US,en;q=0.9,fa;q=0.8",
    }
    try:
        async with httpx.AsyncClient(timeout=web.timeout_s, follow_redirects=True, headers=headers) as client:
            response = await client.post("https://html.duckduckgo.com/html/", data=params)
            if response.status_code >= 400:
                return f"DuckDuckGo returned HTTP {response.status_code}"
            body = response.text
    except httpx.HTTPError as exc:
        return f"search request failed: {exc}"

    links = _RESULT_LINK_RE.findall(body)
    snippets = _RESULT_SNIPPET_RE.findall(body)
    results: list[dict[str, str]] = []
    for index, (href, title_html) in enumerate(links[:max_results]):
        url = _clean_ddg_url(href)
        if not url:
            continue
        snippet = ""
        if index < len(snippets):
            snippet = _strip_html(snippets[index])
        results.append(
            {
                "title": _strip_html(title_html) or url,
                "url": url,
                "snippet": truncate(snippet, 300),
            }
        )
    return results


async def _search_searxng(ctx: ToolContext, query: str, max_results: int) -> list[dict[str, str]] | str:
    base = ctx.settings.web.searxng_url.strip()
    if not base:
        return "search_backend is 'searxng' but no searxng_url is configured"
    try:
        import httpx
    except ImportError:
        return "httpx is not installed"
    try:
        async with httpx.AsyncClient(timeout=ctx.settings.web.timeout_s) as client:
            response = await client.get(
                base.rstrip("/") + "/search", params={"q": query, "format": "json"}
            )
            if response.status_code >= 400:
                return f"SearXNG returned HTTP {response.status_code}"
            payload = response.json()
    except Exception as exc:  # noqa: BLE001
        return f"SearXNG request failed: {exc}"
    results = []
    for item in (payload.get("results") or [])[:max_results]:
        results.append(
            {
                "title": item.get("title") or "",
                "url": item.get("url") or "",
                "snippet": truncate(item.get("content") or "", 300),
            }
        )
    return results


def _clean_ddg_url(href: str) -> str:
    """Unwrap DuckDuckGo's /l/?uddg= redirector."""
    if href.startswith("//"):
        href = "https:" + href
    parsed = urlparse(href)
    if "duckduckgo.com" in (parsed.hostname or "") and parsed.path.startswith("/l/"):
        target = parse_qs(parsed.query).get("uddg", [""])[0]
        return unquote(target)
    return href


__all__ = ["WebFetchTool", "WebSearchTool", "_strip_html"]