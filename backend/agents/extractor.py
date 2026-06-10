import asyncio
import httpx
from bs4 import BeautifulSoup
import re
from typing import List, Callable, Any
from urllib.parse import urlparse
from models.schemas import ExtractorOutput, ExtractedDocument, Source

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

def extract_date(soup: BeautifulSoup, content_text: str) -> str:
    meta_pub = soup.find("meta", property="article:published_time")
    if meta_pub and meta_pub.get("content"):
        return meta_pub.get("content")
    
    meta_date = soup.find("meta", attrs={"name": "date"})
    if meta_date and meta_date.get("content"):
        return meta_date.get("content")
    
    time_tag = soup.find("time", attrs={"datetime": True})
    if time_tag and time_tag.get("datetime"):
        return time_tag.get("datetime")
    
    # Very basic date regex (YYYY-MM-DD or Month DD, YYYY)
    date_match = re.search(r'(\d{4}-\d{2}-\d{2}|[A-Z][a-z]{2,8}\s\d{1,2},\s\d{4})', content_text[:500])
    if date_match:
        return date_match.group(1)
        
    return "unknown"

def clean_content(html: str) -> str:
    import trafilatura
    
    try:
        soup = BeautifulSoup(html, "lxml")
    except Exception:
        soup = BeautifulSoup(html, "html.parser")
        
    extracted_text = trafilatura.extract(html, include_links=False, include_images=False, include_tables=False)
    
    if extracted_text:
        text = extracted_text
    else:
        for tag in REMOVE_TAGS:
            for element in soup.find_all(tag):
                element.decompose()
                
        content_container = None
        for selector in CONTENT_TAGS:
            content_container = soup.select_first(selector)
            if content_container:
                break
                
        if not content_container:
            content_container = soup.find("body") or soup
            
        text = content_container.get_text(separator=" ", strip=True)
        
    text = re.sub(r'\s+', ' ', text)
    
    words = text.split()
    if len(words) > 4000:
        words = words[:4000]
    
    return " ".join(words), len(words), soup

async def fetch_and_extract(client: httpx.AsyncClient, source: Source, index: int, total: int, emit_cb: Callable) -> ExtractedDocument:
    emit_cb("info", f"Processing URL {index}/{total}", "log")
    
    doc = ExtractedDocument(
        title=source.title,
        url=source.url,
        content="",
        publication_date="unknown",
        source_type=classify_source_type(source.url),
        word_count=0,
        extraction_status="failed"
    )
    
    try:
        response = await client.get(source.url, follow_redirects=True)
        if response.status_code in (401, 403):
            doc.extraction_status = "blocked"
            emit_cb("error", f"✗ URL {index}/{total} — Blocked (HTTP {response.status_code}), skipping", "log")
        elif response.status_code != 200:
            doc.extraction_status = "failed"
            emit_cb("error", f"✗ URL {index}/{total} — Failed (HTTP {response.status_code}), skipping", "log")
        else:
            content_text, word_count, soup = clean_content(response.text)
            doc.content = content_text
            doc.word_count = word_count
            doc.publication_date = extract_date(soup, content_text)
            doc.extraction_status = "success"
            
            emit_cb("running", f"Extracted URL {index}/{total} — {source.title} ({word_count} words)", "progress", current=index, total=total)
            emit_cb("success", f"Extracted {word_count} words", "log")
            
    except httpx.TimeoutException:
        doc.extraction_status = "timeout"
        emit_cb("error", f"✗ URL {index}/{total} — Timeout after 10s, skipping", "log")
    except Exception as e:
        doc.extraction_status = "failed"
        emit_cb("error", f"✗ URL {index}/{total} — Error: {str(e)[:50]}, skipping", "log")
        
    return doc

async def run_extractor(sources: List[Source], emit_cb: Callable) -> ExtractorOutput:
    total = len(sources)
    import time
    start_time = time.time()
    
    limits = httpx.Limits(max_keepalive_connections=50, max_connections=100)
    async with httpx.AsyncClient(timeout=10.0, headers={"User-Agent": "Mozilla/5.0 (compatible; ResearchBot/2.0)"}, limits=limits) as client:
        tasks = [fetch_and_extract(client, src, idx + 1, total, emit_cb) for idx, src in enumerate(sources)]
        results = await asyncio.gather(*tasks, return_exceptions=True)
    
    documents = []
    for res in results:
        if isinstance(res, Exception):
            continue
        documents.append(res)
        
    successful = len([d for d in documents if d.extraction_status == "success"])
    total_words = sum(d.word_count for d in documents)
    elapsed = int(time.time() - start_time)
    
    emit_cb("complete", f"Extraction complete — {successful}/{total} pages successful, {total_words} words extracted, {elapsed}s time", "progress")
    emit_cb("complete", f"Complete — {successful} succeeded, {total - successful} failed, {total_words} total words, {elapsed}s time", "log")
    
    return ExtractorOutput(
        documents=documents,
        total_attempted=total,
        total_successful=successful,
        total_words_extracted=total_words
    )
