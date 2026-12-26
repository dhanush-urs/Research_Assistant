"""
Modular Academic Search Connectors for Research OS.

Supports official, free, unauthenticated APIs:
- arXiv (Atom API)
- OpenAlex (REST API)
- Crossref (REST API)
- Semantic Scholar (Graph API v1)
- PubMed (NCBI E-utilities)

No papers, DOIs, authors, or download URLs are ever fabricated.
"""

import asyncio
import logging
import re
import time
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import httpx

from config import settings
from models.schemas import Source

logger = logging.getLogger(__name__)

# Lightweight in-memory TTL cache (15 min) to avoid duplicate external requests across subqueries/reruns
_SEARCH_CACHE: Dict[Tuple[str, str, int], Tuple[float, List[Source]]] = {}
_CACHE_TTL_S = 900.0

# Polite per-host pacing (seconds between calls) to prevent burst 429s
_HOST_MIN_INTERVAL = {
    "arxiv": 1.5,
    "openalex": 0.5,
    "crossref": 1.0,
    "semantic_scholar": 1.2,
    "pubmed": 0.4,
}
_HOST_LAST_CALL: Dict[str, float] = {}
_HOST_LOCKS: Dict[str, asyncio.Lock] = {}

_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "into", "over", "does",
    "what", "when", "where", "which", "how", "why", "will", "next", "five", "years",
    "whether", "across", "using", "about", "their", "than", "between", "reduce",
    "compare", "evaluate", "determine", "need", "need", "production", "systems",
}


def _get_user_agent() -> str:
    mailto = (settings.crossref_mailto or settings.openalex_email or "").strip()
    contact = f"mailto:{mailto}" if mailto else "https://github.com/dhanush-urs/Research_Assistant"
    return f"ResearchOS/2.1 (Academic Research Platform; {contact})"


def _compact_academic_query(query: str, max_words: int = 10) -> str:
    """Trim verbose multi-clause prompts into focused keywords for academic search APIs."""
    tokens = re.findall(r"[A-Za-z0-9\-]{2,}", query or "")
    kept = []
    seen = set()
    for tok in tokens:
        low = tok.lower()
        if low in _STOPWORDS or low in seen:
            continue
        seen.add(low)
        kept.append(tok)
        if len(kept) >= max_words:
            break
    return " ".join(kept) if kept else (query or "").strip()[:120]


async def _pace_host(connector: str) -> None:
    interval = _HOST_MIN_INTERVAL.get(connector, 0.0)
    if interval <= 0:
        return
    lock = _HOST_LOCKS.setdefault(connector, asyncio.Lock())
    async with lock:
        now = time.monotonic()
        last = _HOST_LAST_CALL.get(connector, 0.0)
        wait = interval - (now - last)
        if wait > 0:
            await asyncio.sleep(wait)
        _HOST_LAST_CALL[connector] = time.monotonic()


def _cache_get(connector: str, query: str, max_results: int) -> Optional[List[Source]]:
    key = (connector, query.strip().lower(), max_results)
    entry = _SEARCH_CACHE.get(key)
    if entry and (time.monotonic() - entry[0]) < _CACHE_TTL_S:
        return list(entry[1])
    return None


def _cache_put(connector: str, query: str, max_results: int, items: List[Source]) -> None:
    if not items:
        return
    if len(_SEARCH_CACHE) > 256:
        # Evict oldest quarter
        oldest = sorted(_SEARCH_CACHE.items(), key=lambda kv: kv[1][0])[:64]
        for k, _ in oldest:
            _SEARCH_CACHE.pop(k, None)
    _SEARCH_CACHE[(connector, query.strip().lower(), max_results)] = (time.monotonic(), list(items))


async def _get_with_polite_retry(
    client: httpx.AsyncClient,
    connector: str,
    url: str,
    params: Dict[str, Any],
    timeout: float = 15.0,
) -> Optional[httpx.Response]:
    """Perform GET with per-host pacing and a single Retry-After-respecting retry on 429/503."""
    for attempt in range(2):
        await _pace_host(connector)
        resp = await client.get(url, params=params, timeout=timeout)
        if resp.status_code not in (429, 503) or attempt == 1:
            return resp
        ra = resp.headers.get("Retry-After", "")
        delay = 2.0 * (attempt + 1)
        try:
            delay = min(max(float(ra), 0.5), 6.0)
        except (TypeError, ValueError):
            pass
        logger.info(f"{connector} returned {resp.status_code}; retrying once after {delay:.1f}s")
        await asyncio.sleep(delay)
    return None

_TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "fbclid", "gclid", "mc_cid", "mc_eid", "ref", "source",
}

_BIOMED_TERMS = {
    "clinical", "patient", "disease", "therapy", "drug", "cancer", "tumor",
    "protein", "gene", "genomic", "crispr", "biomarker", "vaccine", "infection",
    "medical", "medicine", "hospital", "biomedical", "neuroscience", "rna", "dna",
    "mrna", "trial", "diagnosis", "treatment", "cardiac", "diabetes", "alzheimer",
}

_USER_AGENT = "ResearchOS/2.0 (Academic Research Platform; mailto:research@example.org)"


def normalize_url(url: str) -> str:
    """Normalize a URL for deterministic deduplication."""
    if not url or not isinstance(url, str):
        return ""
    stripped = url.strip()
    try:
        parsed = urlparse(stripped)
        if parsed.scheme.lower() not in ("http", "https"):
            return ""
        scheme = parsed.scheme.lower()
        netloc = parsed.netloc.lower()
        if netloc.startswith("www."):
            netloc = netloc[4:]
        if (scheme == "http" and netloc.endswith(":80")) or (scheme == "https" and netloc.endswith(":443")):
            netloc = netloc.rsplit(":", 1)[0]
        path = re.sub(r"/{2,}", "/", parsed.path).rstrip("/")
        filtered_params = [
            (k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=False)
            if k.lower() not in _TRACKING_PARAMS
        ]
        filtered_params.sort()
        query = urlencode(filtered_params)
        return urlunparse((scheme, netloc, path, "", query, ""))
    except Exception:
        return ""


def _strip_tags(text: str) -> str:
    if not text:
        return ""
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text)).strip()


def _normalize_doi(doi: Optional[str]) -> Optional[str]:
    if not doi or not isinstance(doi, str):
        return None
    cleaned = doi.strip()
    cleaned = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", cleaned, flags=re.IGNORECASE)
    cleaned = cleaned.strip().lower()
    return cleaned or None


def _reconstruct_openalex_abstract(inverted_index: Optional[Dict[str, List[int]]]) -> str:
    if not inverted_index or not isinstance(inverted_index, dict):
        return ""
    pos_to_word: Dict[int, str] = {}
    for word, positions in inverted_index.items():
        if isinstance(positions, list):
            for p in positions:
                if isinstance(p, int) and p >= 0:
                    pos_to_word[p] = word
    if not pos_to_word:
        return ""
    return " ".join(pos_to_word[i] for i in sorted(pos_to_word.keys()))[:2500]


def is_biomedical_query(query: str) -> bool:
    tokens = set(re.findall(r"[a-z]+", (query or "").lower()))
    return bool(tokens & _BIOMED_TERMS)


async def search_arxiv(
    query: str,
    max_results: int = 5,
    client: Optional[httpx.AsyncClient] = None,
) -> List[Source]:
    """Query the official arXiv Atom API."""
    owns_client = client is None
    if owns_client:
        client = httpx.AsyncClient(timeout=15.0, headers={"User-Agent": _USER_AGENT})
    try:
        # Use all: prefix with cleaned terms for broad precision
        clean_q = re.sub(r"[^\w\s\-]", " ", query).strip()
        params = {
            "search_query": f"all:{clean_q}",
            "start": 0,
            "max_results": max(1, min(max_results, 20)),
            "sortBy": "relevance",
            "sortOrder": "descending",
        }
        resp = await client.get("https://export.arxiv.org/api/query", params=params, timeout=15.0)
        if resp.status_code != 200:
            logger.warning(f"arXiv returned status {resp.status_code}")
            return []

        ns = {"atom": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}
        root = ET.fromstring(resp.text)
        sources: List[Source] = []
        for entry in root.findall("atom:entry", ns):
            entry_id = (entry.findtext("atom:id", "", ns) or "").strip()
            title = re.sub(r"\s+", " ", (entry.findtext("atom:title", "", ns) or "")).strip()
            summary = re.sub(r"\s+", " ", (entry.findtext("atom:summary", "", ns) or "")).strip()
            published = (entry.findtext("atom:published", "", ns) or "").strip()
            if not entry_id or not title:
                continue

            # Prefer https abstract URL
            abs_url = entry_id.replace("http://", "https://")
            pdf_url = None
            for link in entry.findall("atom:link", ns):
                if link.attrib.get("title") == "pdf" or link.attrib.get("type") == "application/pdf":
                    pdf_url = link.attrib.get("href", "").replace("http://", "https://")
                    break

            authors = []
            for author in entry.findall("atom:author", ns):
                name = (author.findtext("atom:name", "", ns) or "").strip()
                if name:
                    authors.append(name)

            doi_el = entry.find("arxiv:doi", ns)
            doi = _normalize_doi(doi_el.text) if doi_el is not None else None
            year = int(published[:4]) if len(published) >= 4 and published[:4].isdigit() else None

            sources.append(Source(
                title=title,
                url=abs_url,
                snippet=summary[:1500],
                credibility_score=0.95,
                domain="arxiv.org",
                authors=authors,
                publication_year=year,
                publication_date=published[:10] if len(published) >= 10 else None,
                doi=doi,
                venue="arXiv",
                pdf_url=pdf_url,
                source_connector="arxiv",
            ))
        return sources
    except Exception as exc:
        logger.warning(f"arXiv search error: {type(exc).__name__}: {str(exc)[:120]}")
        return []
    finally:
        if owns_client:
            await client.aclose()


async def search_openalex(
    query: str,
    max_results: int = 5,
    client: Optional[httpx.AsyncClient] = None,
) -> List[Source]:
    """Query the official OpenAlex REST API with polite pacing, mailto pool, and 429 retry."""
    compact_q = _compact_academic_query(query)
    cached = _cache_get("openalex", compact_q, max_results)
    if cached is not None:
        return cached
    owns_client = client is None
    if owns_client:
        client = httpx.AsyncClient(timeout=15.0, headers={"User-Agent": _get_user_agent()})
    try:
        params: Dict[str, Any] = {
            "search": compact_q,
            "per-page": max(1, min(max_results, 20)),
            "sort": "relevance_score:desc",
        }
        if settings.openalex_email.strip():
            params["mailto"] = settings.openalex_email.strip()
        resp = await _get_with_polite_retry(client, "openalex", "https://api.openalex.org/works", params, timeout=15.0)
        if resp is None or resp.status_code != 200:
            logger.warning(f"OpenAlex returned status {resp.status_code if resp else 'none'}")
            return []
        data = resp.json()
        sources: List[Source] = []
        for work in data.get("results", []):
            title = (work.get("display_name") or work.get("title") or "").strip()
            if not title:
                continue
            doi = _normalize_doi(work.get("doi"))
            primary_loc = work.get("primary_location") or {}
            best_oa = work.get("best_oa_location") or {}
            landing_url = (
                best_oa.get("landing_page_url")
                or primary_loc.get("landing_page_url")
                or (f"https://doi.org/{doi}" if doi else None)
                or work.get("id")
            )
            pdf_url = best_oa.get("pdf_url") or primary_loc.get("pdf_url")
            if not landing_url or not landing_url.startswith(("http://", "https://")):
                continue

            authors = []
            for auth in (work.get("authorships") or [])[:15]:
                name = ((auth.get("author") or {}).get("display_name") or "").strip()
                if name:
                    authors.append(name)

            source_obj = primary_loc.get("source") or {}
            venue = source_obj.get("display_name") or ""
            year = work.get("publication_year")
            pub_date = work.get("publication_date")
            abstract = _reconstruct_openalex_abstract(work.get("abstract_inverted_index"))
            domain = urlparse(landing_url).netloc.lower().replace("www.", "")

            sources.append(Source(
                title=title,
                url=landing_url,
                snippet=abstract[:1500] or f"Peer-indexed scholarly work ({venue or 'OpenAlex'}, {year or 'n.d.'}).",
                credibility_score=0.90,
                domain=domain,
                authors=authors,
                publication_year=year if isinstance(year, int) else None,
                publication_date=pub_date if isinstance(pub_date, str) else None,
                doi=doi,
                venue=venue or None,
                pdf_url=pdf_url if isinstance(pdf_url, str) and pdf_url.startswith(("http://", "https://")) else None,
                source_connector="openalex",
            ))
        _cache_put("openalex", compact_q, max_results, sources)
        return sources
    except Exception as exc:
        logger.warning(f"OpenAlex search error: {type(exc).__name__}: {str(exc)[:120]}")
        return []
    finally:
        if owns_client:
            await client.aclose()


async def search_crossref(
    query: str,
    max_results: int = 5,
    client: Optional[httpx.AsyncClient] = None,
) -> List[Source]:
    """Query the official Crossref REST API with polite pacing, mailto pool, and 429 retry."""
    compact_q = _compact_academic_query(query)
    cached = _cache_get("crossref", compact_q, max_results)
    if cached is not None:
        return cached
    owns_client = client is None
    if owns_client:
        client = httpx.AsyncClient(timeout=15.0, headers={"User-Agent": _get_user_agent()})
    try:
        params: Dict[str, Any] = {
            "query": compact_q,
            "rows": max(1, min(max_results, 20)),
        }
        if settings.crossref_mailto.strip():
            params["mailto"] = settings.crossref_mailto.strip()
        resp = await _get_with_polite_retry(client, "crossref", "https://api.crossref.org/works", params, timeout=15.0)
        if resp is None or resp.status_code != 200:
            logger.warning(f"Crossref returned status {resp.status_code if resp else 'none'}")
            return []
        items = (resp.json().get("message") or {}).get("items") or []
        sources: List[Source] = []
        for item in items:
            titles = item.get("title") or []
            title = _strip_tags(titles[0]) if titles else ""
            doi = _normalize_doi(item.get("DOI"))
            url = item.get("URL") or (f"https://doi.org/{doi}" if doi else "")
            if not title or not url.startswith(("http://", "https://")):
                continue

            authors = []
            for a in (item.get("author") or [])[:15]:
                given = (a.get("given") or "").strip()
                family = (a.get("family") or "").strip()
                full = f"{given} {family}".strip()
                if full:
                    authors.append(full)

            container = item.get("container-title") or []
            venue = container[0] if container else None

            year = None
            pub_date = None
            for date_key in ("published-print", "published-online", "issued", "created"):
                parts = ((item.get(date_key) or {}).get("date-parts") or [[]])[0]
                if parts and isinstance(parts[0], int):
                    year = parts[0]
                    if len(parts) >= 3:
                        pub_date = f"{parts[0]:04d}-{parts[1]:02d}-{parts[2]:02d}"
                    elif len(parts) == 2:
                        pub_date = f"{parts[0]:04d}-{parts[1]:02d}"
                    else:
                        pub_date = f"{parts[0]:04d}"
                    break

            abstract = _strip_tags(item.get("abstract") or "")
            domain = urlparse(url).netloc.lower().replace("www.", "")

            sources.append(Source(
                title=title,
                url=url,
                snippet=abstract[:1500] or f"Crossref-indexed publication ({venue or 'DOI'}, {year or 'n.d.'}).",
                credibility_score=0.90,
                domain=domain,
                authors=authors,
                publication_year=year,
                publication_date=pub_date,
                doi=doi,
                venue=venue,
                source_connector="crossref",
            ))
        _cache_put("crossref", compact_q, max_results, sources)
        return sources
    except Exception as exc:
        logger.warning(f"Crossref search error: {type(exc).__name__}: {str(exc)[:120]}")
        return []
    finally:
        if owns_client:
            await client.aclose()


async def search_semantic_scholar(
    query: str,
    max_results: int = 5,
    client: Optional[httpx.AsyncClient] = None,
) -> List[Source]:
    """Query the Semantic Scholar Graph API v1 (unauthenticated free tier)."""
    owns_client = client is None
    if owns_client:
        client = httpx.AsyncClient(timeout=15.0, headers={"User-Agent": _USER_AGENT})
    try:
        params = {
            "query": query,
            "limit": max(1, min(max_results, 15)),
            "fields": "title,authors,year,venue,abstract,url,externalIds,openAccessPdf,publicationDate",
        }
        resp = await client.get(
            "https://api.semanticscholar.org/graph/v1/paper/search",
            params=params,
            timeout=15.0,
        )
        if resp.status_code == 429:
            logger.info("Semantic Scholar rate-limited (429); skipping connector for this query")
            return []
        if resp.status_code != 200:
            logger.warning(f"Semantic Scholar returned status {resp.status_code}")
            return []
        data = resp.json().get("data") or []
        sources: List[Source] = []
        for paper in data:
            title = (paper.get("title") or "").strip()
            ext_ids = paper.get("externalIds") or {}
            doi = _normalize_doi(ext_ids.get("DOI"))
            oa_pdf = (paper.get("openAccessPdf") or {}).get("url")
            url = paper.get("url") or (f"https://doi.org/{doi}" if doi else "")
            if not title or not url.startswith(("http://", "https://")):
                continue
            authors = [a.get("name", "").strip() for a in (paper.get("authors") or [])[:15] if a.get("name")]
            year = paper.get("year")
            sources.append(Source(
                title=title,
                url=url,
                snippet=(paper.get("abstract") or "")[:1500],
                credibility_score=0.92,
                domain=urlparse(url).netloc.lower().replace("www.", ""),
                authors=authors,
                publication_year=year if isinstance(year, int) else None,
                publication_date=paper.get("publicationDate"),
                doi=doi,
                venue=paper.get("venue") or None,
                pdf_url=oa_pdf if isinstance(oa_pdf, str) and oa_pdf.startswith(("http://", "https://")) else None,
                source_connector="semantic_scholar",
            ))
        return sources
    except Exception as exc:
        logger.warning(f"Semantic Scholar search error: {type(exc).__name__}: {str(exc)[:120]}")
        return []
    finally:
        if owns_client:
            await client.aclose()


async def search_pubmed(
    query: str,
    max_results: int = 5,
    client: Optional[httpx.AsyncClient] = None,
) -> List[Source]:
    """Query NCBI PubMed E-utilities (free unauthenticated API)."""
    owns_client = client is None
    if owns_client:
        client = httpx.AsyncClient(timeout=15.0, headers={"User-Agent": _USER_AGENT})
    try:
        search_resp = await client.get(
            "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi",
            params={"db": "pubmed", "term": query, "retmode": "json", "retmax": max(1, min(max_results, 15))},
            timeout=15.0,
        )
        if search_resp.status_code != 200:
            return []
        ids = (search_resp.json().get("esearchresult") or {}).get("idlist") or []
        if not ids:
            return []

        sum_resp = await client.get(
            "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi",
            params={"db": "pubmed", "id": ",".join(ids), "retmode": "json"},
            timeout=15.0,
        )
        if sum_resp.status_code != 200:
            return []
        result_map = sum_resp.json().get("result") or {}
        sources: List[Source] = []
        for pmid in ids:
            rec = result_map.get(pmid)
            if not isinstance(rec, dict):
                continue
            title = _strip_tags(rec.get("title") or "")
            if not title:
                continue
            authors = [a.get("name", "").strip() for a in (rec.get("authors") or [])[:15] if a.get("name")]
            pub_date = rec.get("pubdate") or ""
            year_match = re.search(r"\b(19|20)\d{2}\b", pub_date)
            year = int(year_match.group(0)) if year_match else None
            doi = None
            for aid in rec.get("articleids") or []:
                if isinstance(aid, dict) and aid.get("idtype") == "doi":
                    doi = _normalize_doi(aid.get("value"))
                    break
            url = f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"
            sources.append(Source(
                title=title,
                url=url,
                snippet=f"PubMed indexed study ({rec.get('fulljournalname') or rec.get('source') or 'PubMed'}, {pub_date or 'n.d.'}).",
                credibility_score=0.98,
                domain="pubmed.ncbi.nlm.nih.gov",
                authors=authors,
                publication_year=year,
                publication_date=pub_date or None,
                doi=doi,
                venue=rec.get("fulljournalname") or rec.get("source") or "PubMed",
                source_connector="pubmed",
            ))
        return sources
    except Exception as exc:
        logger.warning(f"PubMed search error: {type(exc).__name__}: {str(exc)[:120]}")
        return []
    finally:
        if owns_client:
            await client.aclose()


CONNECTORS = {
    "arxiv": search_arxiv,
    "openalex": search_openalex,
    "crossref": search_crossref,
    "semantic_scholar": search_semantic_scholar,
    "pubmed": search_pubmed,
}


async def run_academic_search(
    query: str,
    max_results_per_connector: int = 5,
    connectors: Optional[List[str]] = None,
    max_concurrency: int = 3,
) -> Tuple[List[Source], Dict[str, Any]]:
    """
    Run selected official academic connectors with bounded concurrency and deduplication.

    Returns (deduplicated_sources, stats).
    """
    if connectors is None:
        selected = ["arxiv", "openalex", "crossref", "semantic_scholar"]
        if is_biomedical_query(query):
            selected.append("pubmed")
    else:
        selected = [c for c in connectors if c in CONNECTORS]

    sem = asyncio.Semaphore(max(1, max_concurrency))
    connector_stats: Dict[str, int] = {}

    async with httpx.AsyncClient(
        timeout=15.0,
        headers={"User-Agent": _USER_AGENT},
        follow_redirects=True,
    ) as client:
        async def _call(name: str) -> Tuple[str, List[Source]]:
            async with sem:
                fn = CONNECTORS[name]
                res = await fn(query, max_results=max_results_per_connector, client=client)
                return name, res

        results = await asyncio.gather(*(_call(name) for name in selected), return_exceptions=True)

    deduped: List[Source] = []
    seen_dois: set[str] = set()
    seen_urls: set[str] = set()
    duplicates_removed = 0

    for item in results:
        if isinstance(item, Exception):
            logger.warning(f"Academic connector failed: {item}")
            continue
        name, sources = item
        connector_stats[name] = len(sources)
        for s in sources:
            norm_doi = _normalize_doi(s.doi)
            norm_url = normalize_url(s.url)
            if not norm_url:
                continue
            if (norm_doi and norm_doi in seen_dois) or norm_url in seen_urls:
                duplicates_removed += 1
                continue
            if norm_doi:
                seen_dois.add(norm_doi)
            seen_urls.add(norm_url)
            deduped.append(s)

    return deduped, {
        "connectors_queried": selected,
        "per_connector_counts": connector_stats,
        "unique_sources": len(deduped),
        "duplicates_removed": duplicates_removed,
    }
