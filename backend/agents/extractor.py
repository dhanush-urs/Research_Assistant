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
    domain = urlparse(url).netloc.lower()
    if any(d in domain for d in ["reuters", "bloomberg", "techcrunch", "wired", "forbes", "bbc", "cnn", "nytimes", "wsj", "theverge", "arstechnica"]):
        return "news"
    if any(d in domain for d in ["arxiv", "scholar", "researchgate", "academia", "ncbi", "ieee", "acm", "springer"]):
        return "research"
    if any(d in domain for d in [".io", "blog.", "about.", "newsroom."]):
        return "company"
    if domain.endswith(".gov") or domain.endswith(".edu"):
        return "government"
    return "other"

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

def _compress_text(text: str, max_words: int = 500) -> str:
    """Incremental Compression: Shrink text to dense factual sentences instantly."""
    sentences = re.split(r'(?<=[.!?])\s+', text)
    extracted = []
    word_count = 0
    
    # Priority heuristics: numbers, capitalized entities, definition markers
    for s in sentences:
        if len(s) < 20 or len(s) > 300:
            continue
            
        has_number = any(char.isdigit() for char in s)
        has_def = any(k in s.lower() for k in ["is defined", "means", "refers to", "shows", "found that", "percent", "%", "increased", "decreased"])
        
        if has_number or has_def:
            extracted.append(s.strip())
            word_count += len(s.split())
            
        if word_count >= max_words:
            break
            
    # If heuristics found nothing, just take the first N words (usually intro/abstract)
    if not extracted:
        return " ".join(text.split()[:max_words])
        
    return " ".join(extracted)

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
    # Strategy 1: Direct HTTP GET
    try:
        resp = await client.get(url, follow_redirects=True, timeout=10.0)
        if resp.status_code == 200:
            return resp.text
        elif resp.status_code == 429:
            await asyncio.sleep(2)
            resp = await client.get(url, follow_redirects=True, timeout=10.0)
            if resp.status_code == 200:
                return resp.text
    except Exception:
        pass

    # Strategy 2: Jina Reader API (Great for bypassing some bot protections and extracting clean text)
    try:
        jina_url = f"https://r.jina.ai/{url}"
        resp = await client.get(jina_url, follow_redirects=True, timeout=15.0)
        if resp.status_code == 200:
            return resp.text
    except Exception:
        pass

    # Strategy 3: Web Archive Fallback
    try:
        archive_url = f"http://web.archive.org/web/2/{url}"
        resp = await client.get(archive_url, follow_redirects=True, timeout=15.0)
        if resp.status_code == 200:
            return resp.text
    except Exception:
        pass

    raise Exception("All extraction strategies failed")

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
            
        # Incremental Compression (Phase 4)
        compressed_text = _compress_text(content_text)
        
        doc.content = compressed_text
        doc.word_count = len(compressed_text.split())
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
