import asyncio
import httpx
from bs4 import BeautifulSoup
import re
from typing import List, Callable, Tuple
from urllib.parse import urlparse
from models.schemas import ExtractorOutput, ExtractedDocument, Source
import time
import trafilatura
import traceback

REMOVE_TAGS = ["nav", "header", "footer", "aside", "script", "style", "noscript", "iframe", "form", "button", "advertisement"]
CONTENT_TAGS = ["article", "main", "section", "div[class*=content]", "div[class*=article]", "div[class*=post]", "div[class*=body]"]

def classify_source_type(url: str) -> str:
    parsed = urlparse(url)
    domain = parsed.netloc.lower()
    path = parsed.path.lower()
    
    # Pre-process domain to remove www.
    if domain.startswith("www."):
        domain = domain[4:]
        
    # 1. Standards Body (Check this first to override .gov for nist.gov)
    standards_domains = ["ietf.org", "w3.org", "iso.org", "ansi.org", "nist.gov", "3gpp.org", "itu.int", "etsi.org"]
    if any(d == domain or domain.endswith("." + d) for d in standards_domains):
        return "Standards Body"
        
    # 2. Think Tank (Check before .edu to catch brookings.edu)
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
    if any(d in domain for d in industry_research_domains) or ("microsoft.com" in domain and "research" in path) or ("meta.com" in domain and "research" in path) or ("huggingface.co" in domain and "papers" in path):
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
    """Phase 7: Source Quality Model - Score sources based on domain heuristics."""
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
    """Phase 3: Semantic Chunker - Breaks documents into context-aware passages."""
    from langchain_text_splitters import RecursiveCharacterTextSplitter
    
    # 400 words is roughly 2000 characters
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
                    element.decompose()
                    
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
    except Exception as e:
        traceback.print_exc()
        return "", 0, soup

async def fetch_with_strategy(client: httpx.AsyncClient, url: str) -> str:
    """Waterfall extraction strategy handling 403, 429, and timeouts."""
    # Rotate common user agents to avoid default block
    custom_headers = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.5",
    }
    
    # Strategy 1: Direct HTTP GET (Highest Fidelity)
    try:
        resp = await client.get(url, headers=custom_headers, follow_redirects=True, timeout=10.0)
        if resp.status_code == 200:
            return resp.text
        elif resp.status_code == 429:
            await asyncio.sleep(2)
            resp = await client.get(url, headers=custom_headers, follow_redirects=True, timeout=10.0)
            if resp.status_code == 200:
                return resp.text
    except Exception as e:
        print(f"Direct GET failed for {url[:50]}: {str(e)}")

    # Strategy 2: Jina Reader API with specific headers (Bypasses JS protections)
    try:
        jina_url = f"https://r.jina.ai/{url}"
        # Setting X-No-Cache to prevent stale bad reads, and User-Agent to avoid Jina blocking HTTPX
        jina_headers = {"User-Agent": "AgentOS/1.0", "X-No-Cache": "true"}
        
        # If API key is available in env, use it. Jina public API blocks high-concurrency requests.
        from config import settings
        if getattr(settings, "jina_api_key", None):
            jina_headers["Authorization"] = f"Bearer {settings.jina_api_key}"
            
        resp = await client.get(jina_url, headers=jina_headers, follow_redirects=True, timeout=15.0)
        if resp.status_code == 200:
            return resp.text
        elif resp.status_code == 402 or resp.status_code == 429: # Payment Required or Rate Limited on Jina
            await asyncio.sleep(3)
            resp = await client.get(jina_url, headers=jina_headers, follow_redirects=True, timeout=15.0)
            if resp.status_code == 200:
                return resp.text
    except Exception as e:
        print(f"Jina API failed for {url[:50]}: {str(e)}")

    # Strategy 3: Web Archive Fallback (Slow but reliable)
    try:
        archive_url = f"http://web.archive.org/web/2/{url}"
        resp = await client.get(archive_url, headers=custom_headers, follow_redirects=True, timeout=15.0)
        if resp.status_code == 200:
            return resp.text
    except Exception as e:
        print(f"Archive fallback failed for {url[:50]}: {str(e)}")

    raise Exception("All extraction strategies failed: bot protection, 404, or complete timeout.")

async def process_source(client: httpx.AsyncClient, source: Source, emit_cb: Callable) -> ExtractedDocument:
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
        content_text, word_count, soup = clean_content(html_content)
        
        if word_count < 50:
            doc.extraction_status = "failed"
            emit_cb("error", f"Insufficient content (<50 words): {source.url[:60]}", "log")
            return doc
            
        # Return the full content up to 30000 chars to the chunker instead of compressing it
        doc.content = content_text[:30000]
        doc.word_count = len(doc.content.split())
        doc.publication_date = extract_date(soup, content_text)
        doc.extraction_status = "success"
        
    except httpx.TimeoutException:
        doc.extraction_status = "timeout"
        emit_cb("error", f"Timeout: {source.url[:60]}", "log")
    except Exception as e:
        # Simple heuristic to guess if blocked based on exception or html
        if "403" in str(e) or "401" in str(e) or "blocked" in str(e).lower():
            doc.extraction_status = "blocked"
            emit_cb("error", f"Blocked (403/401): {source.url[:60]}", "log")
        else:
            doc.extraction_status = "failed"
            emit_cb("error", f"Error: {str(e)[:50]} — {source.url[:40]}", "log")
            traceback.print_exc()
        
    return doc

async def run_extractor(sources: List[Source], emit_cb: Callable) -> ExtractorOutput:
    total = len(sources)
    start_time = time.time()
    
    BATCH_REPORT_EVERY = max(1, total // 10)
    completed = [0]
    words_so_far = [0]
    success_count = [0]
    blocked_count = [0]
    timeout_count = [0]
    failed_count = [0]
    
    async def _tracked_fetch(client, src):
        doc = await process_source(client, src, emit_cb)
        completed[0] += 1
        
        if doc.extraction_status == "success":
            success_count[0] += 1
            words_so_far[0] += doc.word_count
        elif doc.extraction_status == "blocked":
            blocked_count[0] += 1
        elif doc.extraction_status == "timeout":
            timeout_count[0] += 1
        else:
            failed_count[0] += 1
            
        if completed[0] % BATCH_REPORT_EVERY == 0 or completed[0] == total:
            emit_cb(
                "running",
                f"Extractor: {completed[0]}/{total} sources processed (Success: {success_count[0]}, Blocked: {blocked_count[0]}, Timeout: {timeout_count[0]}, Failed: {failed_count[0]})",
                "progress",
                current=completed[0],
                total=total,
                metrics={"words_extracted": words_so_far[0]}
            )
        return doc
    
    limits = httpx.Limits(max_keepalive_connections=50, max_connections=100)
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.5",
    }
    
    async with httpx.AsyncClient(timeout=15.0, headers=headers, limits=limits) as client:
        tasks = [_tracked_fetch(client, src) for src in sources]
        results = await asyncio.gather(*tasks, return_exceptions=True)
    
    documents = []
    for res in results:
        if isinstance(res, Exception):
            continue
        documents.append(res)
        
    successful = len([d for d in documents if d.extraction_status == "success"])
    total_words = sum(d.word_count for d in documents if d.extraction_status == "success")
    elapsed = int(time.time() - start_time)
    
    emit_cb("complete", f"Extraction Diagnostics: {successful} succeeded, {blocked_count[0]} blocked, {timeout_count[0]} timed out, {failed_count[0]} failed. {total_words} words total.", "progress")
    
    return ExtractorOutput(
        documents=documents,
        total_attempted=total,
        total_successful=successful,
        total_words_extracted=total_words,
        duration=elapsed
    )
