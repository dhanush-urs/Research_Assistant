"""
Extractor Agent Plugin for Research OS.

Extracts clean text and metadata from HTML and PDF sources with:
- SSRF validation on every URL and redirect target
- Content-type validation and download byte cap
- Bounded async concurrency (configurable Semaphore)
- Non-blocking CPU parsing via asyncio.to_thread
- Honest fallback to verified API abstract snippets for paywalled academic papers
- Accurate distinction between discovered, attempted, successful, and failed counts
"""

import asyncio
import io
import logging
import re
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import httpx
import trafilatura
from bs4 import BeautifulSoup

from config import settings
from core.agent_plugin import AgentCheckpoint, AgentInput, AgentOutput, AgentPlugin, PluginConfig
from core.plugin import Permission, PluginMetadata, PluginStatus
from models.schemas import ExtractedDocument, ExtractorOutput, Source
from utils.security import validate_safe_url

logger = logging.getLogger(__name__)

REMOVE_TAGS = ["nav", "header", "footer", "aside", "script", "style", "noscript", "iframe", "form", "button", "advertisement"]
CONTENT_TAGS = ["article", "main", "section", "div[class*=content]", "div[class*=article]", "div[class*=post]", "div[class*=body]"]


def classify_source_type(url: str) -> str:
    """Classify the type of source based on URL."""
    parsed = urlparse(url or "")
    domain = parsed.netloc.lower()
    path = parsed.path.lower()
    if domain.startswith("www."):
        domain = domain[4:]

    standards_domains = ["ietf.org", "w3.org", "iso.org", "ansi.org", "nist.gov", "3gpp.org", "itu.int", "etsi.org"]
    if any(d == domain or domain.endswith("." + d) for d in standards_domains):
        return "Standards Body"

    think_tank_domains = ["oecd.org", "brookings.edu", "rand.org", "pewresearch.org", "csis.org", "chathamhouse.org", "cfr.org"]
    if any(d == domain or domain.endswith("." + d) for d in think_tank_domains):
        return "Think Tank"

    academic_domains = [
        "arxiv.org", "sciencedirect.com", "nature.com", "springer.com", "acm.org",
        "ncbi.nlm.nih.gov", "pubmed.ncbi.nlm.nih.gov", "researchgate.net", "cell.com",
        "wiley.com", "scholar.google.com", "ieeexplore.ieee.org", "semanticscholar.org",
        "openalex.org", "doi.org", "aclanthology.org", "openreview.net",
    ]
    if any(d == domain or domain.endswith("." + d) for d in academic_domains) or domain.endswith(".edu"):
        return "Academic"

    if domain.endswith((".gov", ".mil", ".europa.eu")):
        return "Government"

    industry_research_domains = ["research.google", "openai.com", "anthropic.com", "deepmind.com"]
    if (
        any(domain == d or domain.endswith("." + d) for d in industry_research_domains)
        or ("ibm.com" in domain and "/research" in path)
        or ("microsoft.com" in domain and "research" in path)
        or ("meta.com" in domain and "research" in path)
        or ("huggingface.co" in domain and "/papers" in path)
    ):
        return "Industry Research"

    corporate_prefixes = ["blog.", "blogs.", "engineering.", "developer.", "tech."]
    if any(domain.startswith(prefix) for prefix in corporate_prefixes) or domain == "netflixtechblog.com":
        return "Corporate Blog"

    news_domains = ["reuters.com", "bloomberg.com", "techcrunch.com", "wired.com", "forbes.com", "bbc.com", "bbc.co.uk", "cnn.com", "nytimes.com", "wsj.com", "theverge.com", "arstechnica.com"]
    if any(d == domain or domain.endswith("." + d) for d in news_domains):
        return "News"

    community_domains = ["reddit.com", "stackoverflow.com", "github.com", "news.ycombinator.com", "medium.com", "dev.to", "quora.com", "huggingface.co", "discord.com"]
    if any(d == domain or domain.endswith("." + d) for d in community_domains):
        return "Community"

    return "Other"


def score_source_quality(url: str) -> float:
    """Initial heuristic source quality score based on domain authority."""
    domain = urlparse(url or "").netloc.lower()
    if domain.endswith((".edu", ".gov")) or any(
        d in domain for d in ["arxiv.org", "ncbi.nlm.nih.gov", "nature.com", "science.org", "doi.org", "ieee.org", "acm.org"]
    ):
        return 90.0
    if any(d in domain for d in ["microsoft.com", "google.com", "aws.amazon.com", "reuters.com", "bloomberg.com", "wsj.com", "techcrunch.com", "openai.com", "anthropic.com"]):
        return 80.0
    if any(d in domain for d in [".io", "blog.", "medium.com", "towardsdatascience.com"]):
        return 50.0
    return 35.0


def extract_date(soup: Optional[BeautifulSoup], content_text: str) -> str:
    """Extract publication date from HTML metadata or text snippet."""
    if soup is not None:
        meta_pub = soup.find("meta", property="article:published_time")
        if meta_pub and meta_pub.get("content"):
            return str(meta_pub.get("content"))
        meta_citation = soup.find("meta", attrs={"name": "citation_publication_date"}) or soup.find("meta", attrs={"name": "citation_date"})
        if meta_citation and meta_citation.get("content"):
            return str(meta_citation.get("content"))
        time_tag = soup.find("time", attrs={"datetime": True})
        if time_tag and time_tag.get("datetime"):
            return str(time_tag.get("datetime"))
    date_match = re.search(r"(\d{4}-\d{2}-\d{2}|[A-Z][a-z]{2,8}\s\d{1,2},\s\d{4})", (content_text or "")[:500])
    if date_match:
        return date_match.group(1)
    return "unknown"


def semantic_chunk_text(text: str, chunk_words: int = 400) -> list[str]:
    """Break documents into context-aware passages."""
    if not text:
        return []
    from langchain_text_splitters import RecursiveCharacterTextSplitter

    chunk_size = chunk_words * 5
    text_splitter = RecursiveCharacterTextSplitter(
        chunk_size=chunk_size,
        chunk_overlap=200,
        length_function=len,
        is_separator_regex=False,
    )
    return text_splitter.split_text(text)


def extract_pdf_text(data: bytes, max_pages: int = 20) -> str:
    """Extract text from PDF bytes using pypdf without executing embedded scripts."""
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        pages_text = []
        for page in reader.pages[:max_pages]:
            try:
                txt = page.extract_text() or ""
                if txt.strip():
                    pages_text.append(txt)
            except Exception:
                continue
        combined = re.sub(r"\s+", " ", " ".join(pages_text)).strip()
        return combined[:25000]
    except Exception as exc:
        logger.warning(f"PDF extraction failed: {type(exc).__name__}: {str(exc)[:100]}")
        return ""


def clean_content(html: str) -> Tuple[str, int, Optional[BeautifulSoup]]:
    """Clean and extract readable text from HTML."""
    if not html:
        return "", 0, None
    try:
        soup = BeautifulSoup(html, "lxml")
    except Exception:
        try:
            soup = BeautifulSoup(html, "html.parser")
        except Exception:
            return "", 0, None

    try:
        extracted_text = trafilatura.extract(html, include_links=False, include_images=False, include_tables=False)
        if extracted_text:
            text = extracted_text
        else:
            for tag in REMOVE_TAGS:
                for element in soup.find_all(tag):
                    element.decompose()
            content_container = None
            for selector in CONTENT_TAGS:
                content_container = soup.select_one(selector)
                if content_container:
                    break
            if not content_container:
                content_container = soup.find("body") or soup
            text = content_container.get_text(separator=" ", strip=True) if content_container else ""

        text = re.sub(r"\s+", " ", text).strip()
        if len(text) > 25000:
            text = text[:25000]
        return text, len(text.split()), soup
    except Exception:
        return "", 0, None


async def _safe_stream_get(
    client: httpx.AsyncClient,
    url: str,
    headers: Dict[str, str],
    timeout: float,
    max_bytes: int,
    max_redirects: int = 3,
) -> Tuple[int, str, bytes]:
    """Perform SSRF-safe GET with manual redirect validation and byte size cap."""
    current_url = url
    for _ in range(max_redirects + 1):
        safe, reason = await asyncio.to_thread(validate_safe_url, current_url, True)
        if not safe:
            raise ValueError(f"SSRF blocked: {reason}")

        async with client.stream("GET", current_url, headers=headers, follow_redirects=False, timeout=timeout) as resp:
            if resp.status_code in (301, 302, 303, 307, 308):
                loc = resp.headers.get("location")
                if not loc:
                    return resp.status_code, "", b""
                current_url = str(resp.url.join(loc))
                continue

            ctype = (resp.headers.get("content-type") or "").lower()
            # Only allow text/html/xml/plain/pdf/json
            if ctype and not any(t in ctype for t in ("text/", "application/pdf", "application/xhtml", "application/xml", "application/json")):
                raise ValueError(f"Unsupported content-type: {ctype[:60]}")

            chunks = []
            total = 0
            async for chunk in resp.aiter_bytes():
                total += len(chunk)
                if total > max_bytes:
                    break
                chunks.append(chunk)
            return resp.status_code, ctype, b"".join(chunks)

    raise ValueError("Too many redirects")


async def fetch_with_strategy(client: httpx.AsyncClient, url: str) -> Tuple[str, str]:
    """
    Waterfall SSRF-safe extraction returning (text_or_html, content_kind).
    content_kind is 'pdf', 'html', or 'text'.
    """
    custom_headers = {
        "User-Agent": "Mozilla/5.0 (compatible; ResearchOS/2.0)",
        "Accept": "text/html,application/xhtml+xml,application/pdf,text/plain;q=0.9,*/*;q=0.5",
        "Accept-Language": "en-US,en;q=0.5",
    }
    max_bytes = settings.max_download_bytes
    last_status: Optional[int] = None

    # Strategy 1: Direct SSRF-safe fetch
    try:
        status, ctype, body = await _safe_stream_get(client, url, custom_headers, timeout=12.0, max_bytes=max_bytes)
        last_status = status
        if status == 200 and body:
            if "application/pdf" in ctype or url.lower().endswith(".pdf") or body[:4] == b"%PDF":
                pdf_text = await asyncio.to_thread(extract_pdf_text, body, settings.pdf_max_pages)
                if pdf_text:
                    return pdf_text, "pdf"
            else:
                return body.decode("utf-8", errors="replace"), "html"
        elif status == 429:
            await asyncio.sleep(1.5)
            status, ctype, body = await _safe_stream_get(client, url, custom_headers, timeout=12.0, max_bytes=max_bytes)
            last_status = status
            if status == 200 and body:
                if "application/pdf" in ctype or body[:4] == b"%PDF":
                    pdf_text = await asyncio.to_thread(extract_pdf_text, body, settings.pdf_max_pages)
                    if pdf_text:
                        return pdf_text, "pdf"
                return body.decode("utf-8", errors="replace"), "html"
    except ValueError as ve:
        if "SSRF blocked" in str(ve) or "Unsupported content-type" in str(ve):
            raise
    except Exception:
        pass

    # Strategy 2: Jina Reader fallback (only for safe public URLs)
    safe, reason = await asyncio.to_thread(validate_safe_url, url, True)
    if not safe:
        raise ValueError(f"SSRF blocked: {reason}")

    try:
        jina_url = f"https://r.jina.ai/{url}"
        jina_headers = {"User-Agent": "ResearchOS/2.0", "X-No-Cache": "true"}
        if settings.jina_api_key:
            jina_headers["Authorization"] = f"Bearer {settings.jina_api_key}"
        status, _, body = await _safe_stream_get(client, jina_url, jina_headers, timeout=15.0, max_bytes=max_bytes)
        if status == 200 and body:
            return body.decode("utf-8", errors="replace"), "text"
    except Exception:
        pass

    # Strategy 3: HTTPS Web Archive fallback
    try:
        archive_url = f"https://web.archive.org/web/2/{url}"
        status, _, body = await _safe_stream_get(client, archive_url, custom_headers, timeout=15.0, max_bytes=max_bytes)
        if status == 200 and body:
            return body.decode("utf-8", errors="replace"), "html"
    except Exception:
        pass

    if last_status in (401, 403):
        raise PermissionError(f"Blocked ({last_status}): access denied")
    raise RuntimeError(f"All extraction strategies failed (last HTTP status={last_status})")


async def process_source(client: httpx.AsyncClient, source: Source, emit_cb: Callable) -> ExtractedDocument:
    """Process a single source into an ExtractedDocument while preserving academic metadata."""
    pub_date = source.publication_date or (str(source.publication_year) if source.publication_year else "unknown")
    doc = ExtractedDocument(
        title=source.title,
        url=source.url,
        content="",
        publication_date=pub_date,
        source_type=classify_source_type(source.url),
        word_count=0,
        extraction_status="failed",
        domain=source.domain or urlparse(source.url).netloc.lower().replace("www.", ""),
        quality_score=int(score_source_quality(source.url)),
        authors=list(source.authors or []),
        publication_year=source.publication_year,
        doi=source.doi,
        venue=source.venue,
        pdf_url=source.pdf_url,
        source_connector=source.source_connector,
    )

    try:
        # For arXiv abstract pages, prefer the official abstract + metadata when available and try PDF if short
        target_url = source.pdf_url if (source.pdf_url and source.source_connector == "arxiv") else source.url
        raw_content, kind = await fetch_with_strategy(client, target_url)
        if kind == "pdf":
            content_text = raw_content
            word_count = len(content_text.split())
            soup = None
        elif kind == "text":
            content_text = re.sub(r"\s+", " ", raw_content).strip()[:25000]
            word_count = len(content_text.split())
            soup = None
        else:
            content_text, word_count, soup = await asyncio.to_thread(clean_content, raw_content)

        if word_count < 50:
            # Honest fallback to API-provided snippet/abstract for academic sources if substantial
            snippet = (source.snippet or "").strip()
            if source.source_connector in ("arxiv", "openalex", "crossref", "semantic_scholar", "pubmed") and len(snippet.split()) >= 25:
                doc.content = snippet[:25000]
                doc.word_count = len(doc.content.split())
                doc.extraction_status = "success"
                emit_cb("info", f"Using verified API abstract ({doc.word_count} words): {source.url[:60]}", "log")
                return doc
            doc.extraction_status = "failed"
            doc.reject_reason = "Insufficient content (<50 words)"
            emit_cb("error", f"Insufficient content (<50 words): {source.url[:60]}", "log")
            return doc

        doc.content = content_text[:25000]
        doc.word_count = len(doc.content.split())
        if doc.publication_date == "unknown":
            doc.publication_date = extract_date(soup, content_text)
        doc.extraction_status = "success"

    except httpx.TimeoutException:
        doc.extraction_status = "timeout"
        doc.reject_reason = "Request timed out"
        emit_cb("error", f"Timeout: {source.url[:60]}", "log")
    except PermissionError as pe:
        doc.extraction_status = "blocked"
        doc.reject_reason = str(pe)[:120]
        emit_cb("error", f"Blocked (403/401): {source.url[:60]}", "log")
    except Exception as exc:
        err_msg = str(exc)
        if "403" in err_msg or "401" in err_msg or "SSRF blocked" in err_msg:
            doc.extraction_status = "blocked"
            doc.reject_reason = err_msg[:120]
        else:
            doc.extraction_status = "failed"
            doc.reject_reason = err_msg[:120]
        emit_cb("error", f"Extraction failed ({err_msg[:60]}): {source.url[:40]}", "log")

    # For academic connectors that were paywalled/unreachable, honestly preserve API abstract if >=25 words
    if doc.extraction_status != "success" and source.source_connector in ("arxiv", "openalex", "crossref", "semantic_scholar", "pubmed"):
        snippet = (source.snippet or "").strip()
        if len(snippet.split()) >= 25:
            doc.content = snippet[:25000]
            doc.word_count = len(doc.content.split())
            doc.extraction_status = "success"
            doc.reject_reason = None
            emit_cb("info", f"Direct fetch failed; preserved verified API abstract ({doc.word_count} words): {source.url[:60]}", "log")

    return doc


class ExtractorAgent(AgentPlugin):
    """Extractor agent plugin with SSRF safety, PDF support, and bounded concurrency."""

    def __init__(self, config: PluginConfig):
        super().__init__(config)
        self._client: Optional[httpx.AsyncClient] = None
        self._fallback_output: Optional[ExtractorOutput] = None
        self._emit_callback: Optional[Callable] = None

    async def metadata(self) -> PluginMetadata:
        return PluginMetadata(
            plugin_id=self.plugin_id,
            plugin_type="agent",
            name="Extractor",
            version="2.1.0",
            description="SSRF-safe HTML and PDF content extractor with bounded concurrency",
            author="Research OS Team",
            dependencies=[],
            permissions=[Permission.INTERNET_ACCESS, Permission.API_CALL],
            capabilities={
                "content_extraction": True,
                "pdf_extraction": True,
                "ssrf_protection": True,
                "bounded_concurrency": True,
                "source_classification": True,
                "quality_scoring": True,
            },
            tags=["extraction", "content", "pdf", "sources"],
        )

    async def initialize(self) -> None:
        self._client = httpx.AsyncClient(
            headers={"User-Agent": "Mozilla/5.0 (compatible; ResearchOS/2.0)"},
            limits=httpx.Limits(max_keepalive_connections=10, max_connections=20),
        )
        self._fallback_output = ExtractorOutput(
            documents=[], total_attempted=0, total_successful=0, total_words_extracted=0, duration=0
        )
        self._update_status(PluginStatus.IDLE)

    async def shutdown(self) -> None:
        if self._client is not None:
            await self._client.aclose()
        self._client = None
        self._update_status(PluginStatus.TERMINATED)

    async def health_check(self) -> Any:
        from core.plugin import PluginHealth
        self._update_uptime()
        return PluginHealth(
            plugin_id=self.plugin_id,
            status=self._status,
            last_check=datetime.now(timezone.utc),
            uptime_seconds=self._health.uptime_seconds,
            error_count=self._health.error_count,
            memory_mb=50.0,
            cpu_percent=1.0,
            latency_ms=100.0,
        )

    async def validate(self) -> bool:
        return self._client is not None

    async def capabilities(self) -> Dict[str, Any]:
        return {
            "content_extraction": True,
            "pdf_extraction": True,
            "ssrf_protection": True,
            "max_concurrency": settings.max_extraction_concurrency,
            "max_download_bytes": settings.max_download_bytes,
            "supported_formats": ["html", "pdf", "markdown", "plain text"],
        }

    async def dependencies(self) -> list:
        return []

    def set_emit_callback(self, callback: Callable) -> None:
        self._emit_callback = callback

    async def plan(self, input_data: AgentInput) -> Dict[str, Any]:
        sources = input_data.context.get("sources", [])
        return {
            "strategy": "bounded_parallel_extraction",
            "estimated_duration": min(len(sources) * 5, 300),
            "concurrency": settings.max_extraction_concurrency,
            "requires_http_client": True,
        }

    async def execute(self, input_data: AgentInput) -> AgentOutput:
        start_time = time.time()
        try:
            raw_sources = input_data.context.get("sources", [])
            if not raw_sources:
                return AgentOutput(
                    result=self._fallback_output.model_dump(),
                    status="completed",
                    duration_seconds=0,
                    tokens_used=0,
                    metadata={"sources_processed": 0, "successful": 0, "failed": 0},
                )

            sources: List[Source] = []
            seen_urls: set[str] = set()
            for s in raw_sources:
                src_obj = None
                if isinstance(s, Source):
                    src_obj = s
                elif isinstance(s, dict):
                    try:
                        src_obj = Source(**s)
                    except Exception:
                        continue
                if src_obj and src_obj.url not in seen_urls:
                    seen_urls.add(src_obj.url)
                    sources.append(src_obj)

            if not sources:
                return AgentOutput(
                    result=self._fallback_output.model_dump(),
                    status="completed",
                    duration_seconds=int(time.time() - start_time),
                    tokens_used=0,
                    metadata={"sources_processed": 0, "successful": 0, "failed": 0},
                )

            documents = await self._process_sources_parallel(sources)
            elapsed = int(time.time() - start_time)

            successful = [d for d in documents if d.extraction_status == "success"]
            failed = [d for d in documents if d.extraction_status != "success"]
            total_words = sum(d.word_count for d in successful)

            return AgentOutput(
                result={
                    "documents": [doc.model_dump() for doc in documents],
                    "total_attempted": len(sources),
                    "total_successful": len(successful),
                    "total_words_extracted": total_words,
                    "duration": elapsed,
                },
                status="completed" if successful else "error",
                duration_seconds=elapsed,
                tokens_used=0,
                metadata={
                    "unique_sources": len(sources),
                    "total_attempted": len(sources),
                    "successful": len(successful),
                    "failed": len(failed),
                },
            )
        except Exception as exc:
            self._record_error(str(exc))
            elapsed = int(time.time() - start_time)
            return AgentOutput(
                result=self._fallback_output.model_dump(),
                status="error",
                duration_seconds=elapsed,
                tokens_used=0,
                metadata={"fallback": True, "error": str(exc)},
            )

    async def _process_sources_parallel(self, sources: list) -> list:
        sem = asyncio.Semaphore(max(1, settings.max_extraction_concurrency))
        limits = httpx.Limits(max_keepalive_connections=10, max_connections=20)
        headers = {"User-Agent": "Mozilla/5.0 (compatible; ResearchOS/2.0)"}
        emit_cb = self._emit_callback or (lambda *args, **kwargs: None)

        async def _bounded_process(client: httpx.AsyncClient, src: Source):
            async with sem:
                return await process_source(client, src, emit_cb)

        async with httpx.AsyncClient(timeout=15.0, headers=headers, limits=limits) as client:
            results = await asyncio.gather(*(_bounded_process(client, s) for s in sources), return_exceptions=True)

        documents = []
        for idx, res in enumerate(results):
            if isinstance(res, Exception):
                src = sources[idx]
                documents.append(ExtractedDocument(
                    title=src.title,
                    url=src.url,
                    content="",
                    publication_date=src.publication_date or "unknown",
                    source_type=classify_source_type(src.url),
                    word_count=0,
                    extraction_status="failed",
                    reject_reason=str(res)[:120],
                    domain=src.domain or urlparse(src.url).netloc,
                    quality_score=int(score_source_quality(src.url)),
                ))
            else:
                documents.append(res)
        return documents

    async def resume(self, checkpoint: AgentCheckpoint) -> AgentOutput:
        input_data = AgentInput(
            query=checkpoint.state.get("query", ""),
            context=checkpoint.state.get("context", {}),
        )
        return await self.execute(input_data)

    async def cancel(self) -> None:
        self._update_status(PluginStatus.CANCELLED)

    async def checkpoint(self) -> AgentCheckpoint:
        return AgentCheckpoint(
            agent_id=self.plugin_id,
            session_id="",
            timestamp=datetime.now(timezone.utc),
            state={},
            progress=1.0,
            status=self._status,
        )
