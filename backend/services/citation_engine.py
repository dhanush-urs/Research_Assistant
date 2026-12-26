"""
Centralized Citation Engine for Research OS.

Provides:
- Deterministic stable source IDs (SHA-256 based, never randomized hash())
- Deduplication by DOI then normalized URL
- IEEE, APA, and BibTeX formatting without fabricating missing metadata
- Inline citation validation distinguishing citation occurrences vs unique cited sources
- Traceable Evidence Appendix generation
"""

import hashlib
import re
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import urlparse

from models.schemas import EvidenceGraphOutput, SourceNode
from services.academic_search import normalize_url


def make_stable_source_id(url: str, domain: Optional[str] = None) -> str:
    """Create a deterministic, restart-stable source ID from normalized URL."""
    norm = normalize_url(url) or (url or "").strip().lower()
    dom = (domain or "").lower().replace("www.", "")
    if not dom and norm:
        try:
            dom = urlparse(norm).netloc.replace("www.", "")
        except Exception:
            dom = "source"
    slug = re.sub(r"[^a-z0-9]+", "-", dom).strip("-")[:20] or "source"
    digest = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:12]
    return f"src_{slug}_{digest}"


def make_stable_claim_id(claim_text: str, source_id: str = "") -> str:
    """Create a deterministic collision-resistant claim ID."""
    text = (claim_text or "").strip().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", text)[:32].strip("-") or "claim"
    digest = hashlib.sha256(f"{text}|{source_id}".encode("utf-8")).hexdigest()[:10]
    return f"claim_{slug}_{digest}"


def _bibtex_escape(value: str) -> str:
    if not value:
        return ""
    return (
        value.replace("\\", "\\\\")
        .replace("{", "\\{")
        .replace("}", "\\}")
        .replace("&", "\\&")
        .replace("%", "\\%")
    )


def _format_authors_ieee(authors: List[str]) -> str:
    if not authors:
        return ""
    if len(authors) > 6:
        return ", ".join(authors[:6]) + ", et al."
    if len(authors) == 1:
        return authors[0]
    return ", ".join(authors[:-1]) + ", and " + authors[-1]


def _format_authors_apa(authors: List[str]) -> str:
    if not authors:
        return ""
    if len(authors) > 7:
        return ", ".join(authors[:6]) + ", ... " + authors[-1]
    if len(authors) == 1:
        return authors[0]
    return ", ".join(authors[:-1]) + ", & " + authors[-1]


def _make_bibtex_key(source: SourceNode, ref_num: int) -> str:
    first_author = source.authors[0].split()[-1] if source.authors else (source.domain or "src").split(".")[0]
    author_slug = re.sub(r"[^a-z0-9]+", "", first_author.lower())[:14] or "src"
    year = str(source.publication_year or "nd")
    return f"{author_slug}{year}s{ref_num}"


class CitationEngine:
    """Manages canonical citation numbering, bibliography export, and integrity checks."""

    def __init__(self, sources: List[SourceNode], passed_only: bool = False):
        raw = [s for s in sources if (not passed_only or s.status == "passed")]
        raw.sort(key=lambda s: (s.status != "passed", -(s.quality_score or 0.0), s.url or ""))

        self.sources: List[SourceNode] = []
        self.url_to_id: Dict[str, int] = {}
        self.norm_url_to_id: Dict[str, int] = {}
        self.doi_to_id: Dict[str, int] = {}
        self.source_id_to_ref: Dict[str, int] = {}

        for src in raw:
            norm_url = normalize_url(src.url)
            doi_key = (src.doi or "").strip().lower() or None

            existing_id = None
            if doi_key and doi_key in self.doi_to_id:
                existing_id = self.doi_to_id[doi_key]
            elif norm_url and norm_url in self.norm_url_to_id:
                existing_id = self.norm_url_to_id[norm_url]
            elif src.url in self.url_to_id:
                existing_id = self.url_to_id[src.url]

            if existing_id is not None:
                # Map alias keys to canonical ref_num without duplicating bibliography entry
                self.url_to_id[src.url] = existing_id
                if src.id:
                    self.source_id_to_ref[src.id] = existing_id
                continue

            ref_num = len(self.sources) + 1
            self.sources.append(src)
            self.url_to_id[src.url] = ref_num
            if norm_url:
                self.norm_url_to_id[norm_url] = ref_num
            if doi_key:
                self.doi_to_id[doi_key] = ref_num
            if src.id:
                self.source_id_to_ref[src.id] = ref_num

    def ref_for_url(self, url: str) -> Optional[int]:
        if url in self.url_to_id:
            return self.url_to_id[url]
        norm = normalize_url(url)
        if norm and norm in self.norm_url_to_id:
            return self.norm_url_to_id[norm]
        return None

    def format_ieee(self) -> str:
        """Format bibliography in IEEE style while keeping [[S#]] anchors."""
        entries = []
        for idx, s in enumerate(self.sources, 1):
            parts = [f"[[S{idx}]]({s.url})"]
            auth_str = _format_authors_ieee(s.authors)
            if auth_str:
                parts.append(f"{auth_str},")
            parts.append(f'"{s.title},"')
            venue = s.venue or (s.domain.replace("www.", "") if s.domain else "")
            if venue:
                parts.append(f"*{venue}*,")
            year = s.publication_year
            if year:
                parts.append(f"{year}.")
            if s.doi:
                parts.append(f"doi: [{s.doi}](https://doi.org/{s.doi}).")
            tier = getattr(s, "quality_tier", "Tier 4")
            parts.append(f"({tier}). [Online]. Available: {s.url}.")
            entries.append(" ".join(parts))
        return "\n\n".join(entries)

    def format_apa(self) -> str:
        """Format bibliography in APA 7 style without fabricating missing fields."""
        entries = []
        for idx, s in enumerate(self.sources, 1):
            auth_str = _format_authors_apa(s.authors) or (s.domain.replace("www.", "") if s.domain else "Unknown source")
            year_str = f"({s.publication_year})." if s.publication_year else "(n.d.)."
            venue = f" *{s.venue}*." if s.venue else ""
            doi_or_url = f"https://doi.org/{s.doi}" if s.doi else s.url
            entries.append(f"[S{idx}] {auth_str} {year_str} {s.title}.{venue} {doi_or_url}")
        return "\n\n".join(entries)

    def format_bibtex(self) -> str:
        """Export bibliography as valid BibTeX entries (never fabricating metadata)."""
        entries = []
        for idx, s in enumerate(self.sources, 1):
            key = _make_bibtex_key(s, idx)
            entry_type = "article" if s.doi or (s.venue and s.venue.lower() != "arxiv") else "misc"
            lines = [f"@{entry_type}{{{key},"]
            lines.append(f"  title = {{{_bibtex_escape(s.title)}}},")
            if s.authors:
                lines.append(f"  author = {{{_bibtex_escape(' and '.join(s.authors))}}},")
            if s.venue:
                field = "journal" if entry_type == "article" else "howpublished"
                lines.append(f"  {field} = {{{_bibtex_escape(s.venue)}}},")
            if s.publication_year:
                lines.append(f"  year = {{{s.publication_year}}},")
            if s.doi:
                lines.append(f"  doi = {{{_bibtex_escape(s.doi)}}},")
            if s.url:
                lines.append(f"  url = {{{_bibtex_escape(s.url)}}},")
            lines.append("}")
            entries.append("\n".join(lines))
        return "\n\n".join(entries)

    def format_sources_appendix(self) -> str:
        blocks = []
        for idx, s in enumerate(self.sources, 1):
            domain = (s.domain or "").replace("www.", "")
            tier = getattr(s, "quality_tier", "Tier 4")
            lines = [
                f"### [S{idx}] {s.title}",
                f"- **Publisher / Venue:** {s.venue or domain or 'Unknown'}",
                f"- **URL:** [{s.url}]({s.url})",
                f"- **Quality Tier:** {tier}",
                f"- **Score:** {s.quality_score}/100",
            ]
            if s.authors:
                lines.append(f"- **Authors:** {', '.join(s.authors[:10])}")
            if s.publication_year:
                lines.append(f"- **Year:** {s.publication_year}")
            if s.doi:
                lines.append(f"- **DOI:** [{s.doi}](https://doi.org/{s.doi})")
            if s.pdf_url:
                lines.append(f"- **Accessible PDF:** [{s.pdf_url}]({s.pdf_url})")
            blocks.append("\n".join(lines))
        return "\n\n".join(blocks)

    def validate_citations(self, report_text: str) -> Dict[str, Any]:
        """
        Validate inline [[S#]] citations against canonical bibliography.
        Separates body text from bibliography/appendix when counting inline occurrences.
        """
        valid_ids = {str(i) for i in range(1, len(self.sources) + 1)}
        # Match body portion before "## Downloadable Research Package" or "### Bibliography"
        body = report_text or ""
        for marker in ("## Downloadable Research Package", "### Bibliography", "## References"):
            idx = body.find(marker)
            if idx != -1:
                body = body[:idx]
                break

        all_body_matches = re.findall(r"\[\[S(\d+)\]\]", body)
        cited_unique = set(all_body_matches)
        invalid_ids = sorted(cited_unique - valid_ids, key=lambda x: int(x))
        valid_cited = sorted(cited_unique & valid_ids, key=lambda x: int(x))
        uncited_ids = sorted(valid_ids - cited_unique, key=lambda x: int(x))

        return {
            "total_bibliography_entries": len(self.sources),
            "citation_occurrences": len(all_body_matches),
            "unique_cited_sources": len(valid_cited),
            "valid_cited_ids": valid_cited,
            "invalid_ids": invalid_ids,
            "uncited_source_ids": uncited_ids,
            "is_valid": len(invalid_ids) == 0,
        }

    def strip_invalid_citations(self, report_text: str) -> Tuple[str, List[str]]:
        result = self.validate_citations(report_text)
        cleaned = report_text
        for bad_id in result["invalid_ids"]:
            cleaned = cleaned.replace(f"[[S{bad_id}]]", "")
        return cleaned, result["invalid_ids"]
