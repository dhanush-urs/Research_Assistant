"""
Sentence-Level & Claim-Level Citation Entailment Engine for Research OS.

Replaces cluster-level citation bundling and arbitrary 15-source truncation with:
1. ClaimEvidenceRecord index linking each claim to its exact accepted [[S#]] sources,
   verification status, confidence, numeric statistics, and verbatim supporting quotes.
2. Relevance-based TF-IDF evidence retrieval + token-aware batching across ALL accepted sources.
3. Post-generation clause/sentence-level citation audit & repair:
   - Per-source entailment verification (prunes spurious cluster-bundled [[S#]] tags)
   - Statistic/number attribution check & re-attribution to true owning accepted source
   - Numerical direction/polarity inversion check (e.g. '19% faster' vs '19% slower')
   - Verbatim quotation verification (length >= 20 chars) against accepted document text
   - Unsupported statement qualification (never fabricates citations)
   - Traceable claim-level Evidence Appendix formatting
"""

from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from models.schemas import EvidenceGraphOutput
from services.academic_search import normalize_url
from services.citation_engine import CitationEngine

logger = logging.getLogger(__name__)


_STOPWORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "been", "being", "but", "by",
    "can", "could", "did", "do", "does", "done", "during", "each", "either",
    "for", "from", "further", "had", "has", "have", "having", "how", "however",
    "if", "in", "into", "is", "it", "its", "just", "may", "might", "more", "most",
    "must", "no", "nor", "not", "of", "on", "only", "or", "other", "our", "out",
    "over", "own", "same", "should", "since", "so", "some", "such", "than", "that",
    "the", "their", "them", "then", "there", "these", "they", "this", "those",
    "through", "thus", "to", "too", "under", "until", "up", "very", "was", "we",
    "were", "what", "when", "where", "which", "while", "who", "will", "with",
    "would", "yet", "across", "also", "both", "between", "within", "without",
    "based", "shows", "show", "showed", "shown", "report", "reports", "reported",
    "study", "studies", "found", "find", "finds", "evidence", "data", "results",
    "result", "using", "used", "use", "often", "many", "much", "make", "makes",
    "high", "higher", "low", "lower", "new", "one", "two", "three", "per", "about",
    "around", "nearly", "almost", "overall", "broad", "broadly", "key", "well",
    "especially", "including", "among", "even", "still", "like", "whether",
})

_STATUS_PRIORITY = {
    "supported": 4,
    "partially_supported": 3,
    "contradicted": 3,
    "insufficient_evidence": 2,
    "unverified": 1,
}

# Directional polarity groups for detecting numerical/directional inversions
_POLARITY_PAIRS = (
    ({"faster", "quicker", "speedup", "speed-up", "accelerated"}, {"slower", "slowdown", "slowed", "delay", "delayed"}),
    ({"increase", "increased", "increases", "higher", "more", "rise", "risen", "rose", "gain", "gains", "growth", "grew"},
     {"decrease", "decreased", "decreases", "lower", "less", "fewer", "drop", "dropped", "reduction", "reduced", "decline", "declined", "fall", "fell"}),
    ({"improve", "improved", "improves", "improvement", "improvements", "better", "benefit", "benefits"},
     {"degrade", "degraded", "degrades", "degradation", "worse", "worsen", "worsened", "harm", "harms", "defect", "defects", "fail", "fails", "failed"}),
)

_STRONG_POSITIVE_RE = re.compile(
    r"\b(consistently\s+improv\w*|always\s+improv\w*|universally\s+\w+|eliminates?\s+\w+|"
    r"guarantees?\s+\w+|proves?\s+that|definitively\s+\w+|clearly\s+outperforms?)\b",
    re.IGNORECASE,
)

_META_PIPELINE_RE = re.compile(
    r"\b(accepted\s+sources?|out\s+of\s+\d+\s+retrieved|topic\s+clusters?|grouped\s+findings?|"
    r"evidence\s+base\s+compris|extracted\s+and\s+linked\s+\d+\s+claims?|rejected\s+sources?|"
    r"corpus\s+size|sources?\s+passed\s+filtering|unique\s+cited\s+sources?|bibliography\s+entries)\b",
    re.IGNORECASE,
)

_CITATION_TAG_RE = re.compile(r"\[\[S(\d+)\]\]")
_CITE_BLOCK_RE = re.compile(r"(?:\s*\[\[S\d+\]\])+")

_PERCENT_RANGE_RE = re.compile(
    r"(?<!\d)(\d+(?:\.\d+)?)\s*(?:%|percent)?\s*(?:–|—|-|to)\s*(\d+(?:\.\d+)?)\s*(?:%|\s+percent\b)",
    re.IGNORECASE,
)
_PERCENT_SINGLE_RE = re.compile(r"(?<!\d)(\d+(?:\.\d+)?)\s*(?:%|\s+percent\b)", re.IGNORECASE)
_MULTIPLIER_RE = re.compile(r"(?<!\w)(\d+(?:\.\d+)?)\s*(?:x|×)(?![a-zA-Z0-9])", re.IGNORECASE)
_CURRENCY_RE = re.compile(r"\$(\d+(?:\.\d+)?)\s*([kmb]|thousand|million|billion|trillion)?\b", re.IGNORECASE)
_UNIT_QTY_RE = re.compile(
    r"(?<!\d)(\d+(?:,\d{3})*(?:\.\d+)?)\s*(?:([kmb])\s*[-\s]*)?(ms|seconds?|minutes?|hours?|days?|weeks?|months?|years?|"
    r"tokens?|developers?|engineers?|teams?|orgs?|organizations?|"
    r"repositories|repos|participants?|studies|papers|benchmarks?|tasks?|issues?)\b",
    re.IGNORECASE,
)

_QUOTED_PHRASE_RE = re.compile(r'["“]([^"”\n]{20,320})["”]')


@dataclass
class ClaimEvidenceRecord:
    claim_ref: str
    claim_id: str
    text: str
    exact_quote: str = ""
    quotes_by_ref: Dict[int, List[str]] = field(default_factory=dict)
    verification_status: str = "unverified"
    confidence: float = 0.0
    supporting_refs: List[int] = field(default_factory=list)
    contradicting_refs: List[int] = field(default_factory=list)
    numbers: List[str] = field(default_factory=list)
    source_domains: List[str] = field(default_factory=list)
    topic_hint: str = ""

    @property
    def all_refs(self) -> List[int]:
        return sorted(set(self.supporting_refs) | set(self.contradicting_refs))


def _norm_ws(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("“", '"').replace("”", '"').replace("’", "'").replace("–", "-").replace("—", "-")).strip()


def _content_tokens(text: str) -> Set[str]:
    cleaned = _CITATION_TAG_RE.sub(" ", text or "")
    cleaned = re.sub(r"\[C\d+\]", " ", cleaned)
    cleaned = re.sub(r"https?://\S+", " ", cleaned)
    tokens = re.findall(r"[a-z][a-z0-9\-]{2,}", cleaned.lower())
    return {t.strip("-") for t in tokens if len(t.strip("-")) >= 3 and t.strip("-") not in _STOPWORDS}


def _estimate_tokens(text: str) -> int:
    return max(1, (len(text or "") + 3) // 4)


def _strip_markup_for_numbers(text: str) -> str:
    t = _CITATION_TAG_RE.sub(" ", text or "")
    t = re.sub(r"\[(?:S|C)\d+\]", " ", t)
    t = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", t)
    t = re.sub(r"https?://\S+", " ", t)
    t = re.sub(r"10\.\d{4,9}/\S+", " ", t)
    t = re.sub(r"^\s*(?:\d+\.|\#{1,6})\s+", " ", t)
    return t


def extract_stats(text: str) -> List[str]:
    """Extract canonical quantitative statistics (percentages, ranges, multipliers, currencies, unit quantities)."""
    cleaned = _strip_markup_for_numbers(text)
    found: List[str] = []
    seen: Set[str] = set()
    consumed_spans: List[Tuple[int, int]] = []

    def _overlaps(s: int, e: int) -> bool:
        return any(not (e <= cs or s >= ce) for cs, ce in consumed_spans)

    for m in _PERCENT_RANGE_RE.finditer(cleaned):
        lo, hi = m.group(1), m.group(2)
        key = f"{lo}-{hi}%"
        if key not in seen:
            seen.add(key)
            found.append(key)
        consumed_spans.append(m.span())

    for m in _PERCENT_SINGLE_RE.finditer(cleaned):
        if _overlaps(*m.span()):
            continue
        # Skip meta-pipeline confidence/quality ratings reported in prose (e.g. "confidence rated at 79.8%")
        ctx_window = cleaned[max(0, m.start() - 36): min(len(cleaned), m.end() + 24)].lower()
        if re.search(r"\b(confidence|consensus\s+confidence|quality\s+score|integrity\s+score|reproducibility)\b", ctx_window):
            continue
        key = f"{m.group(1)}%"
        if key not in seen:
            seen.add(key)
            found.append(key)
        consumed_spans.append(m.span())

    for m in _MULTIPLIER_RE.finditer(cleaned):
        if _overlaps(*m.span()):
            continue
        val = m.group(1)
        if val in ("0", "1"):
            continue
        key = f"{val}x"
        if key not in seen:
            seen.add(key)
            found.append(key)
        consumed_spans.append(m.span())

    for m in _CURRENCY_RE.finditer(cleaned):
        if _overlaps(*m.span()):
            continue
        unit = (m.group(2) or "").lower()[:1]
        key = f"${m.group(1)}{unit}"
        if key not in seen:
            seen.add(key)
            found.append(key)
        consumed_spans.append(m.span())

    for m in _UNIT_QTY_RE.finditer(cleaned):
        if _overlaps(*m.span()):
            continue
        raw_val = m.group(1).replace(",", "")
        scale = (m.group(2) or "").lower()
        unit = m.group(3).lower()
        if unit.endswith("ies"):
            unit = unit[:-3] + "y"
        elif unit.endswith("s") and unit != "ms":
            unit = unit[:-1]
        try:
            num = float(raw_val)
            if scale == "k":
                num *= 1_000
            elif scale == "m":
                num *= 1_000_000
            elif scale == "b":
                num *= 1_000_000_000
            if num <= 5 and not scale and unit in ("study", "paper", "year", "month", "week", "day", "hour", "task", "issue", "repo", "team", "org"):
                continue
            val = str(int(num)) if num.is_integer() else f"{num:g}"
        except ValueError:
            val = raw_val
        key = f"{val} {unit}"
        if key not in seen:
            seen.add(key)
            found.append(key)
        consumed_spans.append(m.span())

    return found


def _stat_pattern(stat: str) -> re.Pattern:
    """Build a boundary-safe regex matching normalized stat variants in prose."""
    if "-" in stat and stat.endswith("%"):
        lo, hi = stat[:-1].split("-", 1)
        return re.compile(
            rf"(?<!\d){re.escape(lo)}\s*(?:%|\s+percent)?\s*(?:–|—|-|to)\s*{re.escape(hi)}\s*(?:%|\s+percent\b)",
            re.IGNORECASE,
        )
    if stat.endswith("%"):
        val = re.escape(stat[:-1])
        return re.compile(rf"(?<!\d){val}\s*(?:%|\s+percent\b)", re.IGNORECASE)
    if stat.endswith("x"):
        val = re.escape(stat[:-1])
        return re.compile(rf"(?<!\d){val}\s*(?:x|×|times|fold)(?![a-zA-Z0-9])", re.IGNORECASE)
    if stat.startswith("$"):
        body = stat[1:]
        if body and body[-1] in ("k", "m", "b", "t"):
            val = re.escape(body[:-1])
            u_map = {"k": r"(?:k|thousand)", "m": r"(?:m|million)", "b": r"(?:b|billion)", "t": r"(?:t|trillion)"}
            return re.compile(rf"\$\s*{val}\s*{u_map[body[-1]]}\b", re.IGNORECASE)
        val = re.escape(body)
        return re.compile(rf"\$\s*{val}(?!\d)", re.IGNORECASE)
    if " " in stat:
        val, unit = stat.split(" ", 1)
        variants = [re.escape(val)]
        if val.isdigit():
            n = int(val)
            if n >= 1000:
                variants.append(re.escape(f"{n:,}"))
            if n >= 1_000_000 and n % 1_000_000 == 0:
                variants.append(rf"{n // 1_000_000}\s*(?:m|million)")
            elif n >= 1_000_000 and n % 100_000 == 0:
                variants.append(rf"{n / 1_000_000:.1f}\s*(?:m|million)")
            if n >= 1_000 and n % 1_000 == 0 and n < 1_000_000:
                variants.append(rf"{n // 1_000}\s*(?:k|thousand)")
            elif n >= 1_000 and n % 100 == 0 and n < 1_000_000:
                variants.append(rf"{n / 1_000:.1f}\s*(?:k|thousand)")
        val_re = "(?:" + "|".join(variants) + ")"
        unit_re = re.escape(unit[:-1] + "ie") if unit.endswith("y") else re.escape(unit)
        return re.compile(rf"(?<!\d){val_re}(?:\s*[-\s]*)?{unit_re}\w*\b", re.IGNORECASE)
    return re.compile(rf"(?<!\d){re.escape(stat)}(?!\d)", re.IGNORECASE)


def _find_stat_windows(text: str, stat: str, radius: int = 160) -> List[str]:
    """Return local passage windows around every occurrence of `stat` in `text`."""
    if not text:
        return []
    pat = _stat_pattern(stat)
    windows: List[str] = []
    for m in pat.finditer(text):
        windows.append(text[max(0, m.start() - radius): min(len(text), m.end() + radius)])
        if len(windows) >= 6:
            break
    # Also support range expressed as two separate boundary mentions? Only if both adjacent in text
    if not windows and "-" in stat and stat.endswith("%"):
        lo, hi = stat[:-1].split("-", 1)
        lo_m = re.search(rf"(?<!\d){re.escape(lo)}(?:\s*%)?", text)
        hi_m = re.search(rf"(?<!\d){re.escape(hi)}\s*%", text)
        if lo_m and hi_m and abs(hi_m.start() - lo_m.end()) <= 25:
            start = max(0, min(lo_m.start(), hi_m.start()) - radius)
            end = min(len(text), max(lo_m.end(), hi_m.end()) + radius)
            windows.append(text[start:end])
    # Support scaled token quantities written without repeating 'token' directly after the number (e.g. "Tokens 400k-1.1M")
    # and bare numeric follow-ups referring to tokens stated earlier in the same window (e.g. "rated at 128,000 tokens, cleared it only up to 64,000.")
    if not windows and stat.endswith(" token"):
        val = stat.split(" ", 1)[0]
        if val.isdigit():
            n = int(val)
            scaled = []
            if n >= 1_000_000 and n % 100_000 == 0:
                scaled.append(rf"{n / 1_000_000:g}\s*m\b")
            elif n >= 1_000 and n % 100 == 0:
                scaled.append(rf"{n / 1_000:g}\s*k\b")
            if n >= 1_000:
                scaled.append(rf"(?:{re.escape(f'{n:,}')}|{re.escape(str(n))})(?!\d)")
            for sp in scaled:
                for m in re.finditer(rf"(?<!\d){sp}", text, re.IGNORECASE):
                    win = text[max(0, m.start() - radius): min(len(text), m.end() + radius)]
                    if "token" in win.lower():
                        windows.append(win)
                        if len(windows) >= 4:
                            break
    return windows


def _stat_context_clause(sentence: str, stat: str, radius_words: int = 10) -> str:
    pat = _stat_pattern(stat)
    m = pat.search(sentence or "")
    if not m:
        return sentence or ""
    left = (sentence[:m.start()]).split()[-radius_words:]
    right = (sentence[m.end():]).split()[:radius_words]
    return " ".join(left + [m.group(0)] + right)


def _token_recall(query_tokens: Set[str], doc_tokens: Set[str]) -> float:
    if not query_tokens:
        return 0.0
    return len(query_tokens & doc_tokens) / len(query_tokens)


def _polarity_conflict(clause_text: str, window_text: str) -> bool:
    """Detect direct numerical polarity inversion (e.g., '19% faster' vs '19% slower')."""
    ct = set(re.findall(r"[a-z\-]+", (clause_text or "").lower()))
    wt = set(re.findall(r"[a-z\-]+", (window_text or "").lower()))
    for pos_words, neg_words in _POLARITY_PAIRS:
        c_pos = bool(ct & pos_words)
        c_neg = bool(ct & neg_words)
        w_pos = bool(wt & pos_words)
        w_neg = bool(wt & neg_words)
        # Skip contrastive clauses ("even as", "yet", "while", "however") that intentionally compare opposite outcomes
        if re.search(r"\b(yet|however|although|while|even\s+as|whereas|despite|but)\b", (clause_text or "").lower()):
            continue
        # Flag only clear unidirectional inversions, not balanced sentences mentioning both sides
        if (c_pos and not c_neg) and (w_neg and not w_pos):
            return True
        if (c_neg and not c_pos) and (w_pos and not w_neg):
            return True
    return False


def _field(obj: Any, name: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def build_accepted_docs_by_ref(citation_engine: CitationEngine, fc_out: Any = None) -> Dict[int, Dict[str, Any]]:
    """Map canonical citation ref_num (1..N) to accepted (status=='passed') document content ONLY."""
    result: Dict[int, Dict[str, Any]] = {}
    docs = _field(fc_out, "documents", []) or []
    by_norm_url: Dict[str, Any] = {}
    for d in docs:
        if _field(d, "status", "") != "passed":
            continue
        url = _field(d, "url", "") or ""
        if not url:
            continue
        norm = normalize_url(url) or url.strip().lower()
        by_norm_url[norm] = d
        by_norm_url[url] = d

    for idx, src in enumerate(citation_engine.sources, 1):
        norm = normalize_url(src.url) or (src.url or "").strip().lower()
        doc = by_norm_url.get(src.url) or by_norm_url.get(norm)
        content = (_field(doc, "content", "") or "") if doc is not None else ""
        result[idx] = {
            "ref_num": idx,
            "source_id": src.id,
            "url": src.url,
            "title": src.title or "",
            "domain": src.domain or "",
            "content": content,
            "content_norm": _norm_ws(content).lower(),
            "title_norm": _norm_ws(src.title or "").lower(),
        }
    return result


def _best_matching_passage(claim_text: str, content: str, max_len: int = 280) -> str:
    """Find best verbatim sentence excerpt from an accepted source matching `claim_text`. Never fabricates."""
    if not content or not claim_text:
        return ""
    c_tokens = _content_tokens(claim_text)
    if not c_tokens:
        return ""
    # Split into rough sentence chunks
    chunks = re.split(r"(?<=[.!?])\s+|\n+", content)
    best_score = 0.0
    best_chunk = ""
    for raw in chunks:
        chunk = _norm_ws(raw)
        if len(chunk) < 25 or len(chunk) > 600:
            continue
        t = _content_tokens(chunk)
        if not t:
            continue
        rec = _token_recall(c_tokens, t)
        if rec > best_score and len(c_tokens & t) >= 2:
            best_score = rec
            best_chunk = chunk
    if best_score < 0.45:
        return ""
    return best_chunk[:max_len] + ("..." if len(best_chunk) > max_len else "")


def build_claim_evidence_index(
    graph: EvidenceGraphOutput,
    citation_engine: CitationEngine,
    fc_out: Any = None,
    claims_out: Any = None,
    extracted_claims_out: Any = None,
    accepted_docs_by_ref: Optional[Dict[int, Dict[str, Any]]] = None,
) -> List[ClaimEvidenceRecord]:
    """
    Build a claim-level provenance index strictly restricted to accepted (passed) sources.
    Preserves individual [[S#]] attribution and verbatim supporting quotes per claim.
    """
    if not graph or not graph.claim_nodes:
        return []

    if accepted_docs_by_ref is None:
        accepted_docs_by_ref = build_accepted_docs_by_ref(citation_engine, fc_out)

    # Map SourceNode.id -> canonical accepted ref_num (only for passed sources in citation_engine)
    source_id_to_ref: Dict[str, int] = dict(citation_engine.source_id_to_ref)
    for s in graph.source_nodes:
        if getattr(s, "status", "") != "passed":
            continue
        ref = citation_engine.ref_for_url(s.url)
        if ref is not None and s.id:
            source_id_to_ref[s.id] = ref

    # Build claim graph edge maps
    supports_by_claim: Dict[str, Set[int]] = {c.id: set() for c in graph.claim_nodes}
    contradicts_by_claim: Dict[str, Set[int]] = {c.id: set() for c in graph.claim_nodes}
    topic_by_id = {t.id: (t.semantic_name or t.name) for t in (graph.topic_nodes or [])}
    topic_by_claim: Dict[str, str] = {}

    for edge in (graph.edges or []):
        rel = getattr(edge, "relationship", "")
        if rel == "SUPPORTS" and edge.target_id in supports_by_claim:
            ref = source_id_to_ref.get(edge.source_id)
            if ref is not None:
                supports_by_claim[edge.target_id].add(ref)
        elif rel == "CONTRADICTS" and edge.target_id in contradicts_by_claim:
            ref = source_id_to_ref.get(edge.source_id)
            if ref is not None:
                contradicts_by_claim[edge.target_id].add(ref)
        elif rel == "BELONGS_TO":
            if edge.source_id in supports_by_claim and edge.target_id in topic_by_id:
                topic_by_claim[edge.source_id] = topic_by_id[edge.target_id]
            elif edge.target_id in supports_by_claim and edge.source_id in topic_by_id:
                topic_by_claim[edge.target_id] = topic_by_id[edge.source_id]

    # Index extracted claims (exact_quote WITH explicit source_id URL!)
    extracted_by_text: Dict[str, List[Tuple[Optional[int], str]]] = {}
    for ec in (_field(extracted_claims_out, "claims", []) or []):
        stmt = _norm_ws(_field(ec, "atomic_statement", "") or "").lower()
        quote = _norm_ws(_field(ec, "exact_quote", "") or "")
        src_url = _field(ec, "source_id", "") or ""
        ref = citation_engine.ref_for_url(src_url) if src_url else None
        if stmt and quote:
            extracted_by_text.setdefault(stmt, []).append((ref, quote))

    # Index verified claims + conflicts (supporting_quotes, status, confidence, sources)
    verified_by_text: Dict[str, Any] = {}
    for bucket in ("verified_claims", "conflicts"):
        for vc in (_field(claims_out, bucket, []) or []):
            ctext = _norm_ws(_field(vc, "claim", "") or "").lower()
            if ctext and ctext not in verified_by_text:
                verified_by_text[ctext] = vc

    records: List[ClaimEvidenceRecord] = []
    for c in graph.claim_nodes:
        ctext = (c.text or "").strip()
        cnorm = _norm_ws(ctext).lower()
        sup_refs = set(supports_by_claim.get(c.id, set()))
        con_refs = set(contradicts_by_claim.get(c.id, set()))
        vc = verified_by_text.get(cnorm)

        # Fallback: accepted sources recorded on EvidenceMatch (strictly filtered to citation_engine!)
        if vc is not None:
            for u in (_field(vc, "supporting_sources", []) or []):
                ref = citation_engine.ref_for_url(u)
                if ref is not None:
                    sup_refs.add(ref)
            for u in (_field(vc, "contradicting_sources", []) or []):
                ref = citation_engine.ref_for_url(u)
                if ref is not None:
                    con_refs.add(ref)

        quotes_by_ref: Dict[int, List[str]] = {}
        primary_quote = ""

        # 1. Exact source-linked quotes from ClaimExtractor
        for ref, q in extracted_by_text.get(cnorm, []):
            if ref is not None and ref in accepted_docs_by_ref:
                quotes_by_ref.setdefault(ref, [])
                if q not in quotes_by_ref[ref]:
                    quotes_by_ref[ref].append(q)
                if not primary_quote:
                    primary_quote = q
                sup_refs.add(ref) if ref not in con_refs else None

        # 2. Supporting quotes from ClaimVerifier (verify which ref actually contains each quote!)
        if vc is not None:
            for raw_q in (_field(vc, "supporting_quotes", []) or []):
                q = _norm_ws(raw_q)
                if not q:
                    continue
                q_low = q.lower()
                matched_ref = None
                for r in sorted(sup_refs | con_refs):
                    d_norm = accepted_docs_by_ref.get(r, {}).get("content_norm", "")
                    if d_norm and q_low[:min(60, len(q_low))] in d_norm:
                        matched_ref = r
                        break
                if matched_ref is not None:
                    quotes_by_ref.setdefault(matched_ref, [])
                    if q not in quotes_by_ref[matched_ref]:
                        quotes_by_ref[matched_ref].append(q)
                if not primary_quote:
                    primary_quote = q

        # 3. Grounded passage fallback directly from accepted doc text (never fabricated)
        if not primary_quote:
            for r in sorted(sup_refs):
                content = accepted_docs_by_ref.get(r, {}).get("content", "")
                p = _best_matching_passage(ctext, content)
                if p:
                    primary_quote = p
                    quotes_by_ref.setdefault(r, []).append(p)
                    break

        status = getattr(c, "verification_status", None) or _field(vc, "verification_status", "unverified") or "unverified"
        conf = float(getattr(c, "confidence", 0.0) or _field(vc, "confidence", 0.0) or 0.0)
        sorted_sup = sorted(sup_refs)
        sorted_con = sorted(con_refs)
        domains = sorted({
            citation_engine.sources[r - 1].domain
            for r in (sorted_sup + sorted_con)
            if 1 <= r <= len(citation_engine.sources) and citation_engine.sources[r - 1].domain
        })

        # Numbers appearing in the claim text itself (and primary quote if any)
        nums = extract_stats(ctext)
        records.append(ClaimEvidenceRecord(
            claim_ref="",
            claim_id=c.id,
            text=ctext,
            exact_quote=primary_quote,
            quotes_by_ref=quotes_by_ref,
            verification_status=status,
            confidence=conf,
            supporting_refs=sorted_sup,
            contradicting_refs=sorted_con,
            numbers=nums,
            source_domains=domains,
            topic_hint=topic_by_claim.get(c.id, ""),
        ))

    # Deterministic ordering so [C1], [C2], ... are reproducible
    records.sort(key=lambda r: (
        -_STATUS_PRIORITY.get(r.verification_status, 0),
        -r.confidence,
        -len(r.supporting_refs),
        r.claim_id,
    ))
    for i, rec in enumerate(records, 1):
        rec.claim_ref = f"C{i}"
    return records


def _tfidf_similarity_scores(query: str, texts: List[str]) -> List[float]:
    """Compute TF-IDF cosine similarity with lexical fallback (handles small/empty corpora safely)."""
    if not texts:
        return []
    q = (query or "").strip()
    if not q:
        return [0.0] * len(texts)
    try:
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.metrics.pairwise import cosine_similarity

        vec = TfidfVectorizer(stop_words="english", min_df=1, max_features=4000)
        mat = vec.fit_transform([q] + texts)
        sims = cosine_similarity(mat[0:1], mat[1:]).flatten()
        return [float(s) if math.isfinite(float(s)) else 0.0 for s in sims]
    except Exception:
        qt = _content_tokens(q)
        return [_token_recall(qt, _content_tokens(t)) for t in texts]


def retrieve_relevant_evidence(
    section_query: str,
    claim_records: List[ClaimEvidenceRecord],
    citation_engine: CitationEngine,
    max_tokens: int = 2400,
    ensure_refs: Optional[Iterable[int]] = None,
    prefer_disputed: bool = False,
    max_quote_chars: int = 190,
) -> Tuple[str, List[int], List[str]]:
    """
    Relevance-based evidence retrieval + token-aware packing across ALL accepted sources.
    Eliminates the arbitrary max_sources=15 cap and forbids cluster-level source bundling.

    Returns:
        (formatted_brief, exposed_source_refs, exposed_claim_refs)
    """
    all_src_count = len(citation_engine.sources)
    if all_src_count == 0 and not claim_records:
        return "Accepted Sources:\nNo accepted sources.\n\nClaim-Level Evidence:\nNo claims recorded.", [], []

    # Score ALL claims
    claim_texts = [f"{r.text} {r.topic_hint} {r.exact_quote[:160]}" for r in claim_records]
    claim_sims = _tfidf_similarity_scores(section_query, claim_texts)
    scored_claims: List[Tuple[float, ClaimEvidenceRecord]] = []
    for sim, rec in zip(claim_sims, claim_records):
        status_boost = 0.05 * _STATUS_PRIORITY.get(rec.verification_status, 0)
        conf_boost = 0.001 * rec.confidence
        dispute_boost = 0.35 if (prefer_disputed and (rec.verification_status == "contradicted" or rec.contradicting_refs)) else 0.0
        scored_claims.append((sim + status_boost + conf_boost + dispute_boost, rec))
    scored_claims.sort(key=lambda x: (-x[0], x[1].claim_ref))

    # Score ALL accepted sources (NO [:15] cap!)
    source_texts = [
        f"{s.title or ''} {s.domain or ''} {s.venue or ''}"
        for s in citation_engine.sources
    ]
    source_sims = _tfidf_similarity_scores(section_query, source_texts)
    source_order = sorted(
        range(1, all_src_count + 1),
        key=lambda ref: (-source_sims[ref - 1], -(citation_engine.sources[ref - 1].quality_score or 0.0), ref),
    )

    # Token-aware packing: ~68% budget for atomic claim cards, ~32% for source directory
    claim_budget = int(max_tokens * 0.68)
    claim_lines: List[str] = []
    used_claim_tokens = 0
    exposed_claim_refs: List[str] = []
    selected_src_refs: Set[int] = set(int(r) for r in (ensure_refs or []) if 1 <= int(r) <= all_src_count)

    for _score, rec in scored_claims:
        sup_str = " ".join(f"[[S{r}]]" for r in rec.supporting_refs) if rec.supporting_refs else "none"
        con_str = " ".join(f"[[S{r}]]" for r in rec.contradicting_refs) if rec.contradicting_refs else ""
        quote_snip = rec.exact_quote[:max_quote_chars].replace("\n", " ").strip()
        if quote_snip and len(rec.exact_quote) > max_quote_chars:
            quote_snip += "..."
        parts = [
            f"- [{rec.claim_ref}] ({rec.verification_status}, {rec.confidence:.0f}%) {rec.text}",
            f"  Supports: {sup_str}" + (f" | Contradicts: {con_str}" if con_str else ""),
        ]
        if quote_snip:
            parts.append(f'  Quote: "{quote_snip}"')
        block = "\n".join(parts)
        cost = _estimate_tokens(block)
        if claim_lines and (used_claim_tokens + cost > claim_budget):
            continue
        claim_lines.append(block)
        used_claim_tokens += cost
        exposed_claim_refs.append(rec.claim_ref)
        selected_src_refs.update(r for r in rec.all_refs if 1 <= r <= all_src_count)

    # Build source directory prioritizing refs from selected claims + ensure_refs,
    # then filling remaining token budget with highest-ranked uncovered accepted sources
    src_budget = max(300, max_tokens - used_claim_tokens)
    ordered_refs: List[int] = []
    seen_refs: Set[int] = set()
    for ref in sorted(selected_src_refs):
        ordered_refs.append(ref)
        seen_refs.add(ref)
    for ref in source_order:
        if ref not in seen_refs:
            ordered_refs.append(ref)
            seen_refs.add(ref)

    src_lines: List[str] = []
    used_src_tokens = 0
    exposed_src_refs: List[int] = []
    for ref in ordered_refs:
        s = citation_engine.sources[ref - 1]
        yr = f", {s.publication_year}" if s.publication_year else ""
        tier = getattr(s, "quality_tier", "Tier 4")
        line = f"- [[S{ref}]] {(s.title or '')[:85]} ({s.domain}{yr}, {tier}, score={int(s.quality_score)})"
        cost = _estimate_tokens(line)
        # Always include refs directly cited by selected claims or explicitly ensured
        if src_lines and (ref not in selected_src_refs) and (used_src_tokens + cost > src_budget):
            continue
        src_lines.append(line)
        used_src_tokens += cost
        exposed_src_refs.append(ref)

    exposed_src_refs.sort()
    # Keep directory sorted by S# for clean prompt reading
    src_lines_sorted = []
    for ref in exposed_src_refs:
        s = citation_engine.sources[ref - 1]
        yr = f", {s.publication_year}" if s.publication_year else ""
        tier = getattr(s, "quality_tier", "Tier 4")
        src_lines_sorted.append(f"- [[S{ref}]] {(s.title or '')[:85]} ({s.domain}{yr}, {tier}, score={int(s.quality_score)})")

    src_header = f"Accepted Sources ({len(exposed_src_refs)}/{all_src_count} indexed in this batch; cite ONLY exact owning [[S#]]):"
    claim_header = (
        f"Claim-Level Evidence ({len(exposed_claim_refs)}/{len(claim_records)} claims; "
        "each claim lists ONLY its own verified [[S#]] source(s) — NEVER bundle unrelated tags):"
    )
    formatted = (
        f"{src_header}\n"
        + ("\n".join(src_lines_sorted) if src_lines_sorted else "No accepted sources.")
        + f"\n\n{claim_header}\n"
        + ("\n".join(claim_lines) if claim_lines else "No verified claims recorded.")
    )
    return formatted, exposed_src_refs, exposed_claim_refs


def compute_uncovered_refs(all_source_count: int, exposed_union: Set[int]) -> List[int]:
    return [r for r in range(1, all_source_count + 1) if r not in exposed_union]


def _ref_supports_stat(
    ref: int,
    stat: str,
    clause_text: str,
    claim_records: List[ClaimEvidenceRecord],
    accepted_docs_by_ref: Dict[int, Dict[str, Any]],
) -> Tuple[bool, float, bool, str]:
    """
    Check if accepted source `ref` genuinely supports `stat` in `clause_text`.
    Returns: (supported, context_score, has_polarity_conflict, evidence_snippet)
    """
    stat_ctx_tokens = _content_tokens(_stat_context_clause(clause_text, stat, radius_words=10))
    stat_pat = _stat_pattern(stat)
    best_score = -1.0
    found = False
    polarity_bad = False
    best_snippet = ""

    # 1. Check claim records directly linked to this ref
    for rec in claim_records:
        if ref not in rec.all_refs:
            continue
        haystack = rec.text + " " + " ".join(rec.quotes_by_ref.get(ref, []))
        if not stat_pat.search(haystack):
            # Also check primary quote only if this ref owns it
            if rec.exact_quote and len(rec.supporting_refs) == 1 and rec.supporting_refs[0] == ref and stat_pat.search(rec.exact_quote):
                haystack = rec.exact_quote
            else:
                continue
        found = True
        rec_tokens = _content_tokens(haystack)
        score = _token_recall(stat_ctx_tokens, rec_tokens) + (0.25 if ref in rec.supporting_refs else 0.05)
        if score > best_score:
            best_score = score
            polarity_bad = _polarity_conflict(clause_text, haystack)
            best_snippet = (rec.quotes_by_ref.get(ref, [rec.exact_quote])[0] or rec.text)[:200]

    # 2. Check full accepted document text around the exact stat
    doc = accepted_docs_by_ref.get(ref)
    if doc and doc.get("content"):
        windows = _find_stat_windows(doc["content"], stat, radius=160)
        for win in windows:
            found = True
            win_tokens = _content_tokens(win)
            score = _token_recall(stat_ctx_tokens, win_tokens)
            if score > best_score:
                best_score = score
                polarity_bad = _polarity_conflict(clause_text, win)
                best_snippet = _norm_ws(win)[:200]

    return found, max(0.0, best_score), polarity_bad, best_snippet


def _ref_supports_text(
    ref: int,
    clause_text: str,
    claim_records: List[ClaimEvidenceRecord],
    accepted_docs_by_ref: Dict[int, Dict[str, Any]],
    query_tokens: Optional[Set[str]] = None,
) -> float:
    """Return entailment overlap score [0, 1+] between accepted source `ref` and a non-statistical clause."""
    c_tokens = _content_tokens(clause_text)
    if query_tokens:
        specific = c_tokens - query_tokens
        if len(specific) >= 2:
            c_tokens = specific
    if not c_tokens:
        return 0.5  # Purely connective sentence with no substantive keywords

    best = 0.0
    for rec in claim_records:
        if ref not in rec.all_refs:
            continue
        hay = rec.text + " " + " ".join(rec.quotes_by_ref.get(ref, []))
        ov = _token_recall(c_tokens, _content_tokens(hay))
        if ov > best:
            best = ov

    doc = accepted_docs_by_ref.get(ref)
    if doc and doc.get("content"):
        doc_tokens = _content_tokens(doc["content"])
        ov = _token_recall(c_tokens, doc_tokens)
        if ov > best:
            best = ov

    return best


def _split_sentence_units(line: str) -> List[Tuple[str, str]]:
    """
    Split a markdown paragraph line into sentence/clause units keeping exact trailing whitespace/delimiters.
    Preserves URLs, decimals, abbreviations, and table cells safely.
    """
    # Split on sentence punctuation followed by whitespace, OR right after a citation block before a new clause/sentence
    pattern = re.compile(r"((?:\[\[S\d+\]\]\s*)+[.;]|(?<!\d)(?<!\bvs)(?<!\be\.g)(?<!\bi\.e)(?<!\bet al)[.!?](?=\s+(?:[A-Z\"“\[]|\*\*))|\s*\[\[S\d+\]\]\s*(?=;\s))")
    parts: List[Tuple[str, str]] = []
    pos = 0
    for m in pattern.finditer(line):
        end = m.end()
        chunk = line[pos:end]
        # Consume trailing whitespace after delimiter
        ws_end = end
        while ws_end < len(line) and line[ws_end] == " ":
            ws_end += 1
        parts.append((chunk, line[end:ws_end]))
        pos = ws_end
    if pos < len(line):
        parts.append((line[pos:], ""))
    return parts


def _split_citation_clauses(sentence: str) -> List[Tuple[str, List[int]]]:
    """
    Split a sentence into (clause_text, [cited_refs]) sub-units when [[S#]] tags appear mid-sentence.
    If only a trailing citation block exists, returns [(body_without_cites, refs)].
    """
    matches = list(_CITE_BLOCK_RE.finditer(sentence))
    if not matches:
        return [(sentence, [])]

    units: List[Tuple[str, List[int]]] = []
    pos = 0
    for m in matches:
        clause = sentence[pos:m.start()]
        refs = [int(x) for x in _CITATION_TAG_RE.findall(m.group(0))]
        units.append((clause, refs))
        pos = m.end()
    tail = sentence[pos:]
    # Attach tiny trailing punctuation (e.g. ".") to last unit
    if tail.strip() in ("", ".", "!", "?", ",", ";", ":"):
        if units:
            last_c, last_r = units[-1]
            units[-1] = (last_c + tail, last_r)
    elif tail.strip():
        units.append((tail, []))
    return units


def _format_tags(refs: List[int]) -> str:
    return " ".join(f"[[S{r}]]" for r in sorted(set(refs)))


def audit_and_repair_citations(
    narrative_body: str,
    citation_engine: CitationEngine,
    claim_records: List[ClaimEvidenceRecord],
    accepted_docs_by_ref: Optional[Dict[int, Dict[str, Any]]] = None,
    fc_out: Any = None,
    research_goal: str = "",
    exposed_source_refs: Optional[Set[int]] = None,
    prune_spurious_tags: bool = True,
    remove_unsupported: bool = True,
) -> Tuple[str, Dict[str, Any]]:
    """
    Audit every factual sentence in `narrative_body` at claim & source level:
    - Validates cited [[S#]] IDs against accepted bibliography (1..N)
    - Verifies each quantitative statistic against its cited [[S#]] source(s)
    - Prunes spurious cluster-bundled [[S#]] tags that do not entail the clause
    - Re-attributes misattributed statistics/quotes to their true owning accepted [[S#]]
    - Flags numerical polarity inversions and strong unsupported absolute claims
    - Verifies verbatim quotes (>= 20 chars) against accepted document full text
    - When remove_unsupported=True (default), REMOVES unsupported fabricated statistics,
      quotes, and unverified statements from the main report body (dropping broken table
      rows & bullets cleanly) and preserves them ONLY in `stats["removed_unsupported"]`.
    """
    if accepted_docs_by_ref is None:
        accepted_docs_by_ref = build_accepted_docs_by_ref(citation_engine, fc_out)

    all_refs = list(range(1, len(citation_engine.sources) + 1))
    valid_ref_set = set(all_refs)
    query_tokens = _content_tokens(research_goal)

    stats: Dict[str, Any] = {
        "sentences_audited": 0,
        "numbers_checked": 0,
        "numbers_verified": 0,
        "numbers_unverified": 0,
        "spurious_tags_pruned": 0,
        "invalid_tags_removed": 0,
        "citations_reattributed": 0,
        "unsupported_qualified": 0,
        "unsupported_removed": 0,
        "quotes_checked": 0,
        "quotes_verified": 0,
        "quotes_unverified": 0,
        "context_warnings": 0,
        "accepted_sources_indexed": len(all_refs),
        "accepted_sources_exposed_union": len(exposed_source_refs) if exposed_source_refs is not None else len(all_refs),
        "repairs": [],
        "warnings": [],
        "removed_unsupported": [],
    }

    lines = (narrative_body or "").splitlines(keepends=True)
    out_lines: List[str] = []
    in_code_block = False
    current_section = ""

    for raw_line in lines:
        line_ending = "\r\n" if raw_line.endswith("\r\n") else ("\n" if raw_line.endswith("\n") else "")
        line = raw_line[:-len(line_ending)] if line_ending else raw_line
        stripped = line.strip()

        if stripped.startswith("```"):
            in_code_block = not in_code_block
            out_lines.append(raw_line)
            continue

        if in_code_block or not stripped:
            out_lines.append(raw_line)
            continue

        if stripped.startswith("#"):
            current_section = stripped.lstrip("#").strip()
            out_lines.append(raw_line)
            continue

        # Skip system warning/info blockquotes and markdown table separator lines
        if stripped.startswith(">") or re.match(r"^\|[\s:\-\|]+\|$", stripped):
            out_lines.append(raw_line)
            continue

        # Preserve markdown table integrity: if any cell has an unsupported stat/quote, drop the entire row
        if stripped.startswith("|") and stripped.endswith("|"):
            cells = line.split("|")
            repaired_cells = []
            row_reasons: List[str] = []
            for cell in cells:
                c_strip = cell.strip()
                if not c_strip or re.match(r"^[\s:\-]+$", c_strip):
                    repaired_cells.append(cell)
                    continue
                new_cell, cell_reasons = _audit_single_unit(
                    c_strip, valid_ref_set, all_refs, claim_records, accepted_docs_by_ref,
                    query_tokens, current_section, stats, prune_spurious_tags,
                )
                row_reasons.extend(cell_reasons)
                lead = cell[: len(cell) - len(cell.lstrip())]
                trail = cell[len(cell.rstrip()):]
                repaired_cells.append(f"{lead}{new_cell}{trail}")
            if remove_unsupported and row_reasons:
                stats["unsupported_removed"] += 1
                stats["removed_unsupported"].append({
                    "type": "table_row",
                    "section": current_section,
                    "reasons": sorted(set(row_reasons)),
                    "text": stripped[:260],
                })
                continue
            out_lines.append("|".join(repaired_cells) + line_ending)
            continue

        prefix_m = re.match(r"^(\s*(?:[-*+]|\d+\.)\s+)", line)
        prefix = prefix_m.group(1) if prefix_m else ""
        body_line = line[len(prefix):]

        sent_units = _split_sentence_units(body_line)
        kept_segments: List[str] = []
        for sent_text, sep in sent_units:
            if not sent_text.strip():
                kept_segments.append(sent_text + sep)
                continue
            new_sent, sent_reasons = _audit_single_unit(
                sent_text, valid_ref_set, all_refs, claim_records, accepted_docs_by_ref,
                query_tokens, current_section, stats, prune_spurious_tags,
            )
            if remove_unsupported and sent_reasons:
                stats["unsupported_removed"] += 1
                stats["removed_unsupported"].append({
                    "type": "bullet" if prefix else "sentence",
                    "section": current_section,
                    "reasons": sorted(set(sent_reasons)),
                    "text": _norm_ws(sent_text)[:260],
                })
                continue
            kept_segments.append(new_sent + sep)

        repaired_body = "".join(kept_segments).strip()
        if not repaired_body:
            # Drop entire empty line / dangling bullet cleanly
            continue
        out_lines.append(f"{prefix}{repaired_body}{line_ending}")

    checked = stats["numbers_checked"]
    stats["number_entailment_rate"] = round((stats["numbers_verified"] / checked * 100.0), 1) if checked > 0 else 100.0
    result_text = re.sub(r"\n{3,}", "\n\n", "".join(out_lines))
    return result_text, stats


def _audit_single_unit(
    text: str,
    valid_ref_set: Set[int],
    all_refs: List[int],
    claim_records: List[ClaimEvidenceRecord],
    accepted_docs_by_ref: Dict[int, Dict[str, Any]],
    query_tokens: Set[str],
    current_section: str,
    stats: Dict[str, Any],
    prune_spurious_tags: bool,
) -> Tuple[str, List[str]]:
    """Audit and repair one sentence or table cell; returns (repaired_text, removal_reasons)."""
    # Don't touch pipeline meta-count sentences in Methodology
    is_meta_methodology = (
        "methodology" in current_section.lower() and bool(_META_PIPELINE_RE.search(text))
    )

    clause_units = _split_citation_clauses(text)
    if len(clause_units) == 1:
        clause_body, raw_refs = clause_units[0]
        if is_meta_methodology:
            # Still remove invalid [[S#]] IDs even inside methodology
            kept = [r for r in raw_refs if r in valid_ref_set]
            stats["invalid_tags_removed"] += len(raw_refs) - len(kept)
            if not raw_refs:
                return text, []
            return _reattach_tags(clause_body, kept, ""), []
        return _audit_clause(
            clause_body, raw_refs, valid_ref_set, all_refs, claim_records,
            accepted_docs_by_ref, query_tokens, stats, prune_spurious_tags,
        )

    # Multi-clause sentence with embedded [[S#]] blocks — audit each clause independently
    out_parts: List[str] = []
    all_reasons: List[str] = []
    for clause_body, raw_refs in clause_units:
        if is_meta_methodology:
            kept = [r for r in raw_refs if r in valid_ref_set]
            stats["invalid_tags_removed"] += len(raw_refs) - len(kept)
            out_parts.append(_reattach_tags(clause_body, kept, "") if raw_refs else clause_body)
        else:
            rep, reasons = _audit_clause(
                clause_body, raw_refs, valid_ref_set, all_refs, claim_records,
                accepted_docs_by_ref, query_tokens, stats, prune_spurious_tags,
            )
            out_parts.append(rep)
            all_reasons.extend(reasons)
    return "".join(out_parts), all_reasons


def _reattach_tags(clause_body: str, refs: List[int], suffix_note: str) -> str:
    """Place formatted [[S#]] tags cleanly before trailing punctuation."""
    body = clause_body.rstrip()
    m = re.search(r"([.!?;:,]+)$", body)
    if m and not re.search(r"\)$", body):
        core = body[:m.start()].rstrip()
        punct = m.group(1)
    else:
        core = body
        punct = ""
    tag_str = f" {_format_tags(refs)}" if refs else ""
    note_str = f" {suffix_note}" if suffix_note else ""
    # Put inline qualification before period for clean Markdown
    if punct == ".":
        return f"{core}{tag_str}{note_str}."
    return f"{core}{tag_str}{punct}{note_str}"


def _audit_clause(
    clause_body: str,
    raw_refs: List[int],
    valid_ref_set: Set[int],
    all_refs: List[int],
    claim_records: List[ClaimEvidenceRecord],
    accepted_docs_by_ref: Dict[int, Dict[str, Any]],
    query_tokens: Set[str],
    stats: Dict[str, Any],
    prune_spurious_tags: bool,
) -> Tuple[str, List[str]]:
    if not clause_body.strip():
        return _reattach_tags(clause_body, [r for r in raw_refs if r in valid_ref_set], ""), []

    stats["sentences_audited"] += 1
    cited_refs = []
    seen_cited: Set[int] = set()
    for r in raw_refs:
        if r not in valid_ref_set:
            stats["invalid_tags_removed"] += 1
            continue
        if r not in seen_cited:
            seen_cited.add(r)
            cited_refs.append(r)

    notes: List[str] = []
    removal_reasons: List[str] = []
    kept_refs: List[int] = list(cited_refs)
    added_refs: List[int] = []
    clause_stats = extract_stats(clause_body)

    # 1. Statistic-level entailment & re-attribution
    stat_supporting_refs: Set[int] = set()
    for st in clause_stats:
        stats["numbers_checked"] += 1
        # Check currently cited refs first
        supported_in_cited: List[Tuple[float, int, bool, str]] = []
        for r in cited_refs:
            ok, sc, pol_bad, snip = _ref_supports_stat(r, st, clause_body, claim_records, accepted_docs_by_ref)
            if ok:
                supported_in_cited.append((sc, r, pol_bad, snip))

        if supported_in_cited:
            supported_in_cited.sort(key=lambda x: (-x[0], x[1]))
            best_sc, best_r, pol_bad, snip = supported_in_cited[0]
            # Verify contextual match (avoid unrelated same-number collision like 10% adoption vs 10% speedup)
            if best_sc >= 0.08 or len(stat_supporting_refs) == 0:
                stats["numbers_verified"] += 1
                for _sc, r, _pb, _sn in supported_in_cited:
                    stat_supporting_refs.add(r)
                if pol_bad:
                    stats["context_warnings"] += 1
                    stats["warnings"].append(f"Polarity conflict near '{st}' vs [S{best_r}]: {clause_body[:100]}")
                    note = "*(context caveat: source direction differs)*"
                    if note not in notes:
                        notes.append(note)
                continue

        # Not entailed by cited tags → search ALL accepted sources (1..N) for true owner
        candidates: List[Tuple[float, int, bool, str]] = []
        for r in all_refs:
            if r in cited_refs:
                continue
            ok, sc, pol_bad, snip = _ref_supports_stat(r, st, clause_body, claim_records, accepted_docs_by_ref)
            if ok and sc >= 0.25:
                candidates.append((sc, r, pol_bad, snip))

        if candidates:
            candidates.sort(key=lambda x: (-x[0], x[1]))
            best_sc, best_r, pol_bad, snip = candidates[0]
            stats["numbers_verified"] += 1
            stat_supporting_refs.add(best_r)
            if best_r not in kept_refs and best_r not in added_refs:
                added_refs.append(best_r)
                stats["citations_reattributed"] += 1
                stats["repairs"].append({
                    "type": "reattribute_stat",
                    "stat": st,
                    "from_refs": cited_refs,
                    "to_ref": best_r,
                    "score": round(best_sc, 2),
                    "snippet": snip[:140],
                })
            if pol_bad:
                stats["context_warnings"] += 1
                stats["warnings"].append(f"Polarity conflict near '{st}' vs [S{best_r}]: {clause_body[:100]}")
                note = "*(context caveat: source direction differs)*"
                if note not in notes:
                    notes.append(note)
        else:
            stats["numbers_unverified"] += 1
            stats["unsupported_qualified"] += 1
            removal_reasons.append(f"unverified_statistic:{st}")
            note = "*(statistic unverified in accepted evidence)*"
            if note not in notes:
                notes.append(note)
            stats["warnings"].append(f"Unverified stat '{st}': {clause_body[:100]}")

    # 2. Prune spurious cluster-bundled tags (only if we have real tags to evaluate)
    if prune_spurious_tags and cited_refs:
        if clause_stats and stat_supporting_refs:
            # Keep tags that actually own at least one stat in the clause OR strongly entail non-stat text
            new_kept: List[int] = []
            for r in kept_refs:
                if r in stat_supporting_refs:
                    new_kept.append(r)
                    continue
                ov = _ref_supports_text(r, clause_body, claim_records, accepted_docs_by_ref, query_tokens)
                if ov >= 0.45:
                    new_kept.append(r)
                else:
                    stats["spurious_tags_pruned"] += 1
                    stats["repairs"].append({
                        "type": "prune_spurious_tag",
                        "removed_ref": r,
                        "kept_refs": sorted(stat_supporting_refs),
                        "clause": clause_body.strip()[:120],
                    })
            kept_refs = new_kept
        elif not clause_stats and len(kept_refs) >= 1:
            # Score every cited tag against the non-statistical claim text
            scored = [
                (_ref_supports_text(r, clause_body, claim_records, accepted_docs_by_ref, query_tokens), r)
                for r in kept_refs
            ]
            max_ov = max(sc for sc, _r in scored)
            if max_ov < 0.12:
                # Zero evidence backing across all cited tags — drop fabricated/unrelated attribution and mark for removal/qualification
                stats["spurious_tags_pruned"] += len(kept_refs)
                stats["unsupported_qualified"] += 1
                removal_reasons.append("unsupported_claim")
                kept_refs = []
                note = "*(unverified in accepted evidence)*"
                if note not in notes:
                    notes.append(note)
            elif len(kept_refs) > 1:
                threshold = max(0.28, max_ov * 0.55)
                new_kept = []
                for sc, r in scored:
                    if sc >= threshold:
                        new_kept.append(r)
                    else:
                        stats["spurious_tags_pruned"] += 1
                kept_refs = new_kept or [max(scored, key=lambda x: x[0])[1]]

    final_refs = sorted(set(kept_refs) | set(added_refs))

    # 3. Verbatim quotation check (double-quoted phrases >= 20 chars, excluding titles & meta labels)
    for qm in _QUOTED_PHRASE_RE.finditer(clause_body):
        raw_q = qm.group(1)
        q_norm = _norm_ws(raw_q).lower().strip(".,;:!? ")
        if len(q_norm) < 20 or len(q_norm.split()) < 4:
            continue
        if q_norm.startswith(("opposing evidence", "supporting evidence", "verification status")):
            continue
        # Skip exact or substring source titles wrapped in quotes
        if any(q_norm in d.get("title_norm", "") for d in accepted_docs_by_ref.values() if d.get("title_norm")):
            continue
        stats["quotes_checked"] += 1
        probe = q_norm[:min(80, len(q_norm))]
        found_cited = any(probe in accepted_docs_by_ref.get(r, {}).get("content_norm", "") for r in final_refs)
        if found_cited:
            stats["quotes_verified"] += 1
            if "unsupported_claim" in removal_reasons:
                removal_reasons.remove("unsupported_claim")
                notes = [n for n in notes if n != "*(unverified in accepted evidence)*"]
                stats["unsupported_qualified"] = max(0, stats["unsupported_qualified"] - 1)
            continue
        other_owner = next(
            (r for r in all_refs if probe in accepted_docs_by_ref.get(r, {}).get("content_norm", "")),
            None,
        )
        if other_owner is not None:
            stats["quotes_verified"] += 1
            if "unsupported_claim" in removal_reasons:
                removal_reasons.remove("unsupported_claim")
                notes = [n for n in notes if n != "*(unverified in accepted evidence)*"]
                stats["unsupported_qualified"] = max(0, stats["unsupported_qualified"] - 1)
            if other_owner not in final_refs:
                final_refs.append(other_owner)
                final_refs.sort()
                stats["citations_reattributed"] += 1
                stats["repairs"].append({
                    "type": "reattribute_quote",
                    "to_ref": other_owner,
                    "quote": raw_q[:100],
                })
        else:
            stats["quotes_unverified"] += 1
            removal_reasons.append("unverified_quote")
            note = "*(quote unverified verbatim)*"
            if note not in notes:
                notes.append(note)
            stats["warnings"].append(f"Unverified quote: {raw_q[:80]}")

    # 4. Context / strong-claim check against contradicted or mixed linked claims
    if _STRONG_POSITIVE_RE.search(clause_body) and final_refs:
        clause_tokens = _content_tokens(clause_body)
        has_contra = False
        for rec in claim_records:
            if not (set(final_refs) & set(rec.all_refs)):
                continue
            if rec.verification_status == "contradicted" or rec.contradicting_refs:
                if _token_recall(clause_tokens, _content_tokens(rec.text)) >= 0.25:
                    has_contra = True
                    break
        if has_contra:
            stats["context_warnings"] += 1
            note = "*(context caveat: linked evidence is mixed or contradicted)*"
            if note not in notes:
                notes.append(note)
            stats["warnings"].append(f"Overstated positive claim against mixed/contradicted evidence: {clause_body[:100]}")

    if not raw_refs and not final_refs and not notes:
        return clause_body, removal_reasons
    return _reattach_tags(clause_body, final_refs, " ".join(notes)), removal_reasons


def format_traceable_evidence_appendix(
    claim_records: List[ClaimEvidenceRecord],
    citation_engine: CitationEngine,
) -> str:
    """Format claim-level provenance appendix showing [C#], status, exact [[S#]] refs, and verbatim quotes."""
    if not claim_records:
        return "No verified claims were recorded in the evidence graph."

    blocks: List[str] = []
    for rec in claim_records:
        sup_str = _format_tags(rec.supporting_refs) if rec.supporting_refs else "—"
        con_str = _format_tags(rec.contradicting_refs) if rec.contradicting_refs else "—"
        lines = [
            f"### [{rec.claim_ref}] {rec.text}",
            f"- **Verification Status:** {rec.verification_status} (Confidence: {rec.confidence:.0f}%)",
            f"- **Supporting Evidence:** {sup_str}",
            f"- **Opposing Evidence:** {con_str}",
        ]
        if rec.quotes_by_ref:
            for r in sorted(rec.quotes_by_ref):
                q = rec.quotes_by_ref[r][0].replace("\n", " ").strip()
                if q:
                    lines.append(f'- **Supporting Passage [S{r}]:** "{q[:320]}"')
        elif rec.exact_quote:
            q = rec.exact_quote.replace("\n", " ").strip()
            lines.append(f'- **Supporting Passage:** "{q[:320]}"')
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)
