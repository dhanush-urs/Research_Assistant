"""
Extractor Agent Plugin for Research OS.

Migrated from the original extractor.py to use the AgentPlugin interface.
"""

import asyncio
import httpx
from bs4 import BeautifulSoup
import re
from typing import Dict, Any, Optional, Callable, Tuple
from urllib.parse import urlparse
from datetime import datetime
import time
import trafilatura

from core.agent_plugin import AgentPlugin, AgentInput, AgentOutput, AgentCheckpoint, PluginConfig
from core.plugin import PluginStatus, PluginMetadata, Permission
from models.schemas import ExtractorOutput, ExtractedDocument, Source
from config import settings
from utils.retries import with_retries


REMOVE_TAGS = ["nav", "header", "footer", "aside", "script", "style", "noscript", "iframe", "form", "button", "advertisement"]
CONTENT_TAGS = ["article", "main", "section", "div[class*=content]", "div[class*=article]", "div[class*=post]", "div[class*=body]"]


def classify_source_type(url: str) -> str:
    """Classify the type of source based on URL"""
    parsed = urlparse(url)
    domain = parsed.netloc.lower()
    path = parsed.path.lower()
    
    # Pre-process domain to remove www.
    if domain.startswith("www."):
        domain = domain[4:]
    
    # 1. Standards Body
    standards_domains = ["ietf.org", "w3.org", "iso.org", "ansi.org", "nist.gov", "3gpp.org", "itu.int", "etsi.org"]
    if any(d == domain or domain.endswith("." + d) for d in standards_domains):
        return "Standards Body"
    
    # 2. Think Tank
    think_tank_domains = ["oecd.org", "brookings.edu", "rand.org", "pewresearch.org", "csis.org", "chathamhouse.org", "cfr.org"]
    if any(d == domain or domain.endswith("." + d) for d in think_tank_domains):
        return "Think Tank"
    
    # 3. Academic
    academic_domains = ["arxiv.org", "sciencedirect.com", "nature.com", "springer.com", "acm.org", "ncbi.nlm.nih.gov", "researchgate.net", "cell.com", "wiley.com", "scholar.google.com", "ieeexplore.ieee.org"]
    if any(d == domain or domain.endswith("." + d) for d in academic_domains) or domain.endswith(".edu"):
        return "Academic"
    
    # 4. Government
    if domain.endswith(".gov") or domain.endswith(".mil") or domain.endswith(".europa.eu"):
        return "Government"
    
    # 5. Industry Research
    industry_research_domains = ["research.google", "openai.com", "anthropic.com", "deepmind.com", "ibm.com/research"]
    if any(d in domain for d in industry_research_domains) or ("microsoft.com" in domain and "research" in path) or ("meta.com" in domain and "research" in path):
        return "Industry Research"
    
    # 6. Corporate Blog
    corporate_prefixes = ["blog.", "blogs.", "engineering.", "developer.", "tech."]
    if any(domain.startswith(prefix) for prefix in corporate_prefixes) or domain == "netflixtechblog.com":
        return "Corporate Blog"
    
    # 7. News
    news_domains = ["reuters.com", "bloomberg.com", "techcrunch.com", "wired.com", "forbes.com", "bbc.com", "bbc.co.uk", "cnn.com", "nytimes.com", "wsj.com", "theverge.com", "arstechnica.com"]
    if any(d == domain or domain.endswith("." + d) for d in news_domains):
        return "News"
    
    # 8. Community
    community_domains = ["reddit.com", "stackoverflow.com", "github.com", "news.ycombinator.com", "medium.com", "dev.to", "quora.com", "huggingface.co", "discord.com"]
    if any(d == domain or domain.endswith("." + d) for d in community_domains):
        return "Community"
    
    return "Other"


def score_source_quality(url: str) -> float:
    """Score source quality based on domain heuristics"""
    domain = urlparse(url).netloc.lower()
    
    # Peer-reviewed & high authority
    if domain.endswith(".edu") or domain.endswith(".gov") or any(d in domain for d in ["arxiv.org", "ncbi.nlm.nih.gov", "nature.com", "science.org"]):
        return 95.0
    
    # Major technical vendor & reputable news
    if any(d in domain for d in ["microsoft.com", "google.com", "aws.amazon.com", "reuters.com", "bloomberg.com", "wsj.com", "techcrunch.com"]):
        return 85.0
    
    # Standard blogs / company news
    if any(d in domain for d in [".io", "blog.", "medium.com", "towardsdatascience.com"]):
        return 50.0
    
    # Random domains
    return 30.0


def extract_date(soup: BeautifulSoup, content_text: str) -> str:
    """Extract publication date from HTML"""
    meta_pub = soup.find("meta", property="article:published_time")
    if meta_pub and meta_pub.get("content"):
        return meta_pub.get("content")
    
    time_tag = soup.find("time", attrs={"datetime": True})
    if time_tag and time_tag.get("datetime"):
        return time_tag.get("datetime")
    
    date_match = re.search(r'(\d{4}-\d{2}-\d{2}|[A-Z][a-z]{2,8}\s\d{1,2},\s\d{4})', content_text[:500])
    if date_match:
        return date_match.group(1)
    
    return "unknown"


def semantic_chunk_text(text: str, chunk_words: int = 400) -> list[str]:
    """Break documents into context-aware passages"""
    from langchain_text_splitters import RecursiveCharacterTextSplitter
    
    chunk_size = chunk_words * 5
    chunk_overlap = 200
    
    text_splitter = RecursiveCharacterTextSplitter(
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        length_function=len,
        is_separator_regex=False,
    )
    
    chunks = text_splitter.split_text(text)
    return chunks


def clean_content(html: str) -> Tuple[str, int, BeautifulSoup]:
    """Clean and extract content from HTML"""
    if not html:
        return "", 0, None
    
    try:
        soup = BeautifulSoup(html, "lxml")
    except Exception:
        try:
            soup = BeautifulSoup(html, "html.parser")
        except Exception:
            return "", 0, None
    
    if soup is None:
        return "", 0, None
    
    try:
        extracted_text = trafilatura.extract(html, include_links=False, include_images=False, include_tables=False)
        
        if extracted_text:
            text = extracted_text
        else:
            for tag in REMOVE_TAGS:
                for element in soup.find_all(tag):
                    element.decompose()  # FIX: was missing () — was a no-op before
                    
            content_container = None
            for selector in CONTENT_TAGS:
                if not selector:
                    continue
                content_container = soup.select_one(selector)
                if content_container:
                    break
                    
            if not content_container:
                content_container = soup.find("body") or soup
                
            text = content_container.get_text(separator=" ", strip=True) if content_container else ""
            
        text = re.sub(r'\s+', ' ', text)
        
        if len(text) > 20000:
            text = text[:20000]
        
        word_count = len(text.split())
        return text, word_count, soup
    except Exception:
        return "", 0, None


async def fetch_with_strategy(client: httpx.AsyncClient, url: str) -> str:
    """Waterfall extraction strategy for handling 403, 429, and timeouts"""
    custom_headers = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.5",
    }
    
    # Strategy 1: Direct HTTP GET
    try:
        resp = await client.get(url, headers=custom_headers, follow_redirects=True, timeout=10.0)
        if resp.status_code == 200:
            return resp.text
        elif resp.status_code == 429:
            await asyncio.sleep(2)
            resp = await client.get(url, headers=custom_headers, follow_redirects=True, timeout=10.0)
            if resp.status_code == 200:
                return resp.text
    except Exception:
        pass
    
    # Strategy 2: Jina Reader API
    try:
        jina_url = f"https://r.jina.ai/{url}"
        jina_headers = {"User-Agent": "AgentOS/1.0", "X-No-Cache": "true"}
        
        if getattr(settings, "jina_api_key", None):
            jina_headers["Authorization"] = f"Bearer {settings.jina_api_key}"
            
        resp = await client.get(jina_url, headers=jina_headers, follow_redirects=True, timeout=15.0)
        if resp.status_code == 200:
            return resp.text
        elif resp.status_code == 402 or resp.status_code == 429:
            await asyncio.sleep(3)
            resp = await client.get(jina_url, headers=jina_headers, follow_redirects=True, timeout=15.0)
            if resp.status_code == 200:
                return resp.text
    except Exception:
        pass
    
    # Strategy 3: Web Archive Fallback
    try:
        archive_url = f"http://web.archive.org/web/2/{url}"
        resp = await client.get(archive_url, headers=custom_headers, follow_redirects=True, timeout=15.0)
        if resp.status_code == 200:
            return resp.text
    except Exception as e:
        pass
    
    raise Exception("All extraction strategies failed")


async def process_source(client: httpx.AsyncClient, source: Source, emit_cb: Callable) -> ExtractedDocument:
    """Process a single source and extract structured data"""
    doc = ExtractedDocument(
        title=source.title,
        url=source.url,
        content="",
        publication_date="unknown",
        source_type=classify_source_type(source.url),
        word_count=0,
        extraction_status="failed",
        domain=urlparse(source.url).netloc,
        quality_score=int(score_source_quality(source.url))
    )
    
    try:
        html_content = await fetch_with_strategy(client, source.url)
        content_text, word_count, soup = await asyncio.to_thread(clean_content, html_content)
        
        if word_count < 50:
            doc.extraction_status = "failed"
            emit_cb("error", f"Insufficient content (<50 words): {source.url[:60]}", "log")
            return doc
            
        doc.content = content_text[:30000]
        doc.word_count = len(doc.content.split())
        doc.publication_date = extract_date(soup, content_text)
        doc.extraction_status = "success"
        
    except httpx.TimeoutException:
        doc.extraction_status = "timeout"
        emit_cb("error", f"Timeout: {source.url[:60]}", "log")
    except Exception as e:
        if "403" in str(e) or "401" in str(e) or "blocked" in str(e).lower():
            doc.extraction_status = "blocked"
            emit_cb("error", f"Blocked (403/401): {source.url[:60]}", "log")
        else:
            doc.extraction_status = "failed"
            emit_cb("error", f"Error: {str(e)[:50]} — {source.url[:40]}", "log")
    
    return doc


class ExtractorAgent(AgentPlugin):
    """
    Extractor agent plugin for Research OS.
    
    Extracts content from web sources using waterfall strategy.
    """
    
    def __init__(self, config: PluginConfig):
        super().__init__(config)
        self._client = None
        self._fallback_output = None
        self._emit_callback = None
    
    async def metadata(self) -> PluginMetadata:
        """Return extractor agent metadata"""
        return PluginMetadata(
            plugin_id=self.plugin_id,
            plugin_type="agent",
            name="Extractor",
            version="2.0.0",
            description="Content extraction agent using waterfall strategy with multiple fallbacks",
            author="Research OS Team",
            dependencies=[],
            permissions=[Permission.INTERNET_ACCESS, Permission.API_CALL],
            capabilities={
                "content_extraction": True,
                "waterfall_strategy": True,
                "source_classification": True,
                "quality_scoring": True
            },
            tags=["extraction", "content", "sources"]
        )
    
    async def initialize(self) -> None:
        """Initialize the extractor agent"""
        self._client = httpx.AsyncClient(
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.5",
            }
        )
        
        # Create fallback output
        self._fallback_output = ExtractorOutput(
            documents=[],
            total_attempted=0,
            total_successful=0,
            total_words_extracted=0,
            duration=0
        )
        
        self._update_status(PluginStatus.IDLE)
    
    async def shutdown(self) -> None:
        """Shutdown the extractor agent"""
        await self._client.aclose()
        self._client = None
        self._update_status(PluginStatus.TERMINATED)
    
    async def health_check(self) -> Any:
        """Check extractor agent health"""
        from core.plugin import PluginHealth
        self._update_uptime()
        
        return PluginHealth(
            plugin_id=self.plugin_id,
            status=self._status,
            last_check=datetime.utcnow(),
            uptime_seconds=self._health.uptime_seconds,
            error_count=self._health.error_count,
            memory_mb=50.0,
            cpu_percent=1.0,
            latency_ms=100.0
        )
    
    async def validate(self) -> bool:
        """Validate extractor agent state"""
        return self._client is not None
    
    async def capabilities(self) -> Dict[str, Any]:
        """Return extractor agent capabilities"""
        return {
            "content_extraction": True,
            "waterfall_strategy": True,
            "source_classification": True,
            "quality_scoring": True,
            "supported_formats": ["html", "markdown", "plain text"],
            "extraction_strategies": ["direct", "jina", "webarchive"]
        }
    
    async def dependencies(self) -> list:
        """Return extractor agent dependencies"""
        return []
    
    def set_emit_callback(self, callback: Callable) -> None:
        """Set the emit callback for progress updates"""
        self._emit_callback = callback
    
    async def plan(self, input_data: AgentInput) -> Dict[str, Any]:
        """Plan execution strategy for the given input"""
        sources = input_data.context.get("sources", [])
        
        return {
            "strategy": "parallel_extraction",
            "estimated_duration": 600,
            "batch_size": min(len(sources), 50),
            "requires_http_client": True
        }
    
    async def execute(self, input_data: AgentInput) -> AgentOutput:
        """Execute the extractor agent's primary function"""
        start_time = time.time()
        
        try:
            # Extract sources from context
            raw_sources = input_data.context.get("sources", [])
            if not raw_sources:
                raise ValueError("No sources provided in context")
            
            # Normalize: sources may arrive as dicts (LangGraph serializes state as dicts)
            # or as Source objects. Convert everything to Source objects.
            sources = []
            for s in raw_sources:
                if isinstance(s, Source):
                    sources.append(s)
                elif isinstance(s, dict):
                    try:
                        sources.append(Source(**s))
                    except Exception as conv_err:
                        print(f"[EXTRACTOR] Could not convert source dict: {conv_err}")
                else:
                    print(f"[EXTRACTOR] Unexpected source type {type(s).__name__}: {str(s)[:80]}")
            
            print(f"[EXTRACTOR] execute(): {len(raw_sources)} raw -> {len(sources)} valid Source objects")
            
            if not sources:
                raise ValueError(
                    f"No valid Source objects after normalization "
                    f"(received {len(raw_sources)} items of type "
                    f"{type(raw_sources[0]).__name__ if raw_sources else 'none'})"
                )
            
            # Process sources in parallel
            documents = await self._process_sources_parallel(sources)
            
            elapsed = int(time.time() - start_time)
            
            successful = [d for d in documents if d.extraction_status == "success"]
            total_words = sum(d.word_count for d in successful)
            print(f"[EXTRACTOR] Done: {len(successful)}/{len(sources)} successful, {total_words} words")
            
            if not successful and sources:
                raise RuntimeError(f"Extraction failed for all {len(sources)} sources. All sources were blocked or unreachable.")
            
            return AgentOutput(
                result={
                    "documents": [doc.model_dump() for doc in documents],
                    "total_attempted": len(sources),
                    "total_successful": len(successful),
                    "total_words_extracted": total_words
                },
                status="completed",
                duration_seconds=elapsed,
                tokens_used=0,
                metadata={
                    "sources_processed": len(sources),
                    "successful": len(successful),
                    "failed": len([d for d in documents if d.extraction_status == "failed"])
                }
            )
            
        except Exception as e:
            self._record_error(str(e))
            print(f"[EXTRACTOR] execute() failed with exception: {type(e).__name__}: {e}")
            
            elapsed = int(time.time() - start_time)
            
            return AgentOutput(
                result=self._fallback_output.model_dump(),
                status="error",
                duration_seconds=elapsed,
                tokens_used=0,
                metadata={"fallback": True, "error": str(e)}
            )
    
    async def _process_sources_parallel(self, sources: list) -> list:
        """Process multiple sources in parallel"""
        limits = httpx.Limits(max_keepalive_connections=50, max_connections=100)
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.5",
        }
        
        # Ensure emit_cb is always callable even if callback was never set
        emit_cb = self._emit_callback or (lambda *args, **kwargs: None)
        
        async with httpx.AsyncClient(timeout=15.0, headers=headers, limits=limits) as client:
            tasks = [process_source(client, source, emit_cb) for source in sources]
            results = await asyncio.gather(*tasks, return_exceptions=True)
            
        documents = []
        for i, res in enumerate(results):
            if isinstance(res, Exception):
                print(f"[EXTRACTOR] Source {i} raised exception in gather: {type(res).__name__}: {res}")
                continue
            documents.append(res)
        
        return documents
    
    async def resume(self, checkpoint: AgentCheckpoint) -> AgentOutput:
        """Resume execution from a checkpoint"""
        # For extractor, resume is same as execute since it's stateless
        input_data = AgentInput(
            query=checkpoint.state.get("query", ""),
            context=checkpoint.state.get("context", {})
        )
        return await self.execute(input_data)
    
    async def cancel(self) -> None:
        """Cancel ongoing execution"""
        self._update_status(PluginStatus.CANCELLED)
    
    async def checkpoint(self) -> AgentCheckpoint:
        """Create a checkpoint of current execution state"""
        return AgentCheckpoint(
            agent_id=self.plugin_id,
            session_id="",
            timestamp=datetime.utcnow(),
            state={},  # Extractor is stateless
            progress=1.0,
            status=self._status
        )
