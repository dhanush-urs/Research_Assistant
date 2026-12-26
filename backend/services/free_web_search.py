"""
Free, unauthenticated general web search connectors for Research OS.

Uses only official, public, no-key JSON APIs (no scraping, no CAPTCHA bypassing):
- Wikipedia MediaWiki Search API (encyclopedic overview & canonical references)
- Hacker News Algolia Search API (engineering articles, benchmarks, blog posts, news)
- DuckDuckGo Instant Answer API (concise entity summaries & related authoritative links)

Never fabricates URLs, titles, or snippets.
"""

import asyncio
import logging
import re
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import httpx

from models.schemas import Source
from services.academic_search import normalize_url

logger = logging.getLogger(__name__)

_USER_AGENT = "ResearchOS/2.1 (Academic Research Platform; https://github.com/dhanush-urs/Research_Assistant)"
_FREE_WEB_CACHE: Dict[Tuple[str, int], Tuple[float, Tuple[List[Source], Dict[str, Any]]]] = {}
_CACHE_TTL_S = 900.0


def _strip_html(text: str) -> str:
    if not text:
        return ""
    cleaned = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", cleaned).strip()


def _domain_of(url: str) -> str:
    try:
        host = urlparse(url).netloc.lower()
        return host[4:] if host.startswith("www.") else host
    except Exception:
        return ""


async def search_wikipedia(
    query: str,
    max_results: int = 4,
    client: Optional[httpx.AsyncClient] = None,
) -> List[Source]:
    """Query the official Wikipedia MediaWiki Search API."""
    owns = client is None
    if owns:
        client = httpx.AsyncClient(timeout=12.0, headers={"User-Agent": _USER_AGENT})
    try:
        resp = await client.get(
            "https://en.wikipedia.org/w/api.php",
            params={
                "action": "query",
                "list": "search",
                "srsearch": query,
                "format": "json",
                "srlimit": max(1, min(max_results, 10)),
            },
            timeout=12.0,
        )
        if resp.status_code != 200:
            logger.warning(f"Wikipedia returned status {resp.status_code}")
            return []
        hits = (resp.json().get("query") or {}).get("search") or []
        out: List[Source] = []
        for hit in hits:
            title = (hit.get("title") or "").strip()
            if not title:
                continue
            slug = title.replace(" ", "_")
            url = f"https://en.wikipedia.org/wiki/{slug}"
            snippet = _strip_html(hit.get("snippet") or "")
            ts = hit.get("timestamp") or ""
            year = int(ts[:4]) if len(ts) >= 4 and ts[:4].isdigit() else None
            out.append(Source(
                title=f"{title} - Wikipedia",
                url=url,
                snippet=snippet[:1500],
                credibility_score=0.65,
                domain="en.wikipedia.org",
                publication_year=year,
                publication_date=ts[:10] if len(ts) >= 10 else None,
                source_connector="wikipedia",
            ))
        return out
    except Exception as exc:
        logger.warning(f"Wikipedia search error: {type(exc).__name__}: {str(exc)[:120]}")
        return []
    finally:
        if owns:
            await client.aclose()


async def search_hn_algolia(
    query: str,
    max_results: int = 5,
    client: Optional[httpx.AsyncClient] = None,
) -> List[Source]:
    """Query the official Hacker News Algolia Search API for linked external articles."""
    owns = client is None
    if owns:
        client = httpx.AsyncClient(timeout=12.0, headers={"User-Agent": _USER_AGENT})
    try:
        resp = await client.get(
            "https://hn.algolia.com/api/v1/search",
            params={
                "query": query,
                "hitsPerPage": max(1, min(max_results * 2, 20)),
                "tags": "story",
            },
            timeout=12.0,
        )
        if resp.status_code != 200:
            logger.warning(f"HN Algolia returned status {resp.status_code}")
            return []
        hits = resp.json().get("hits") or []
        out: List[Source] = []
        for hit in hits:
            url = (hit.get("url") or "").strip()
            title = (hit.get("title") or "").strip()
            if not url.startswith(("http://", "https://")) or not title:
                continue
            created = hit.get("created_at") or ""
            year = int(created[:4]) if len(created) >= 4 and created[:4].isdigit() else None
            points = hit.get("points") or 0
            comments = hit.get("num_comments") or 0
            snippet = _strip_html(hit.get("story_text") or "") or (
                f"External article referenced on Hacker News ({points} points, {comments} comments)."
            )
            out.append(Source(
                title=title,
                url=url,
                snippet=snippet[:1500],
                credibility_score=0.50,
                domain=_domain_of(url),
                publication_year=year,
                publication_date=created[:10] if len(created) >= 10 else None,
                source_connector="hn_algolia",
            ))
            if len(out) >= max_results:
                break
        return out
    except Exception as exc:
        logger.warning(f"HN Algolia search error: {type(exc).__name__}: {str(exc)[:120]}")
        return []
    finally:
        if owns:
            await client.aclose()


async def search_ddg_instant(
    query: str,
    max_results: int = 4,
    client: Optional[httpx.AsyncClient] = None,
) -> List[Source]:
    """Query the official DuckDuckGo Instant Answer JSON API."""
    owns = client is None
    if owns:
        client = httpx.AsyncClient(timeout=12.0, headers={"User-Agent": _USER_AGENT})
    try:
        resp = await client.get(
            "https://api.duckduckgo.com/",
            params={
                "q": query,
                "format": "json",
                "no_redirect": 1,
                "no_html": 1,
            },
            timeout=12.0,
        )
        if resp.status_code != 200:
            return []
        data = resp.json()
        out: List[Source] = []

        abstract_url = (data.get("AbstractURL") or "").strip()
        abstract_text = _strip_html(data.get("AbstractText") or "")
        heading = (data.get("Heading") or query).strip()
        if abstract_url.startswith(("http://", "https://")) and abstract_text:
            out.append(Source(
                title=heading,
                url=abstract_url,
                snippet=abstract_text[:1500],
                credibility_score=0.60,
                domain=_domain_of(abstract_url),
                source_connector="ddg_instant",
            ))

        for item in data.get("RelatedTopics") or []:
            if len(out) >= max_results:
                break
            if not isinstance(item, dict):
                continue
            first_url = (item.get("FirstURL") or "").strip()
            text = _strip_html(item.get("Text") or "")
            if first_url.startswith(("http://", "https://")) and text:
                out.append(Source(
                    title=text[:90],
                    url=first_url,
                    snippet=text[:1500],
                    credibility_score=0.45,
                    domain=_domain_of(first_url),
                    source_connector="ddg_instant",
                ))
        return out
    except Exception as exc:
        logger.warning(f"DDG Instant Answer error: {type(exc).__name__}: {str(exc)[:120]}")
        return []
    finally:
        if owns:
            await client.aclose()


FREE_WEB_CONNECTORS = {
    "wikipedia": search_wikipedia,
    "hn_algolia": search_hn_algolia,
    "ddg_instant": search_ddg_instant,
}


async def run_free_web_search(
    query: str,
    max_results_per_connector: int = 4,
    connectors: Optional[List[str]] = None,
    max_concurrency: int = 3,
) -> Tuple[List[Source], Dict[str, Any]]:
    """Run free unauthenticated web search connectors with bounded concurrency and dedup."""
    selected = [c for c in (connectors or list(FREE_WEB_CONNECTORS.keys())) if c in FREE_WEB_CONNECTORS]
    cache_key = (f"{'|'.join(selected)}::{query.strip().lower()}", max_results_per_connector)
    cached = _FREE_WEB_CACHE.get(cache_key)
    if cached and (time.monotonic() - cached[0]) < _CACHE_TTL_S:
        return list(cached[1][0]), dict(cached[1][1])
    sem = asyncio.Semaphore(max(1, max_concurrency))
    stats: Dict[str, int] = {}

    async with httpx.AsyncClient(
        timeout=12.0,
        headers={"User-Agent": _USER_AGENT},
        follow_redirects=True,
    ) as client:
        async def _call(name: str):
            async with sem:
                res = await FREE_WEB_CONNECTORS[name](query, max_results=max_results_per_connector, client=client)
                return name, res

        results = await asyncio.gather(*(_call(n) for n in selected), return_exceptions=True)

    deduped: List[Source] = []
    seen_urls: set[str] = set()
    for item in results:
        if isinstance(item, Exception):
            logger.warning(f"Free web connector failed: {item}")
            continue
        name, sources = item
        stats[name] = len(sources)
        for s in sources:
            norm = normalize_url(s.url)
            if not norm or norm in seen_urls:
                continue
            seen_urls.add(norm)
            deduped.append(s)

    out_stats = {
        "connectors_queried": selected,
        "per_connector_counts": stats,
        "unique_sources": len(deduped),
    }
    if deduped:
        if len(_FREE_WEB_CACHE) > 128:
            oldest = sorted(_FREE_WEB_CACHE.items(), key=lambda kv: kv[1][0])[:32]
            for k, _ in oldest:
                _FREE_WEB_CACHE.pop(k, None)
        _FREE_WEB_CACHE[cache_key] = (time.monotonic(), (list(deduped), dict(out_stats)))
    return deduped, out_stats
