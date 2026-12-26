"""
Export subsystem for Research OS.

Supports real, standards-compliant exports:
- Markdown (.md)
- JSON package (.json)
- CSV structured evidence (.csv)
- BibTeX bibliography (.bib)
- DOCX Word document (.docx via python-docx)
- PDF document (.pdf via PyMuPDF Story using built-in embedded fonts — zero Atkinson warnings!)
"""

import csv
import html
import io
import json
import re
from typing import Any, Dict, List, Optional, Tuple

from models.schemas import SourceNode
from services.citation_engine import CitationEngine


def _source_nodes_from_state(state: Dict[str, Any]) -> List[SourceNode]:
    graph = state.get("evidence_graph") or {}
    nodes = graph.get("source_nodes") or []
    out: List[SourceNode] = []
    for n in nodes:
        if isinstance(n, SourceNode):
            out.append(n)
        elif isinstance(n, dict) and n.get("url"):
            try:
                normalized = dict(n)
                normalized.setdefault("quality_score", 0.0)
                normalized.setdefault("domain", "")
                normalized.setdefault("title", normalized["url"])
                normalized.setdefault("source_type", "unknown")
                out.append(SourceNode(**normalized))
            except Exception:
                continue
    return out


def export_markdown(report: str) -> Tuple[bytes, str, str]:
    return (report or "").encode("utf-8"), "text/markdown; charset=utf-8", "research-report.md"


def export_json(session_payload: Dict[str, Any]) -> Tuple[bytes, str, str]:
    return json.dumps(session_payload, indent=2, default=str).encode("utf-8"), "application/json", "research-package.json"


def export_bibtex(state: Dict[str, Any]) -> Tuple[bytes, str, str]:
    nodes = _source_nodes_from_state(state)
    engine = CitationEngine(nodes, passed_only=True)
    if not engine.sources:
        engine = CitationEngine(nodes, passed_only=False)
    bib = engine.format_bibtex() or "% No citable sources recorded for this session.\n"
    return bib.encode("utf-8"), "application/x-bibtex; charset=utf-8", "bibliography.bib"


def export_csv(state: Dict[str, Any]) -> Tuple[bytes, str, str]:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "claim_id", "claim", "verification_status", "confidence",
        "support_count", "contradiction_count", "source_domain_count",
        "supporting_sources", "contradicting_sources",
    ])
    claims_state = state.get("claims") or {}
    all_matches = list(claims_state.get("verified_claims") or []) + list(claims_state.get("conflicts") or [])
    for m in all_matches:
        if not isinstance(m, dict):
            continue
        writer.writerow([
            m.get("claim_id", ""),
            m.get("claim", ""),
            m.get("verification_status", "unverified"),
            m.get("confidence", 0.0),
            m.get("support_count", 0),
            m.get("contradiction_count", 0),
            m.get("source_domain_count", 0),
            "; ".join(m.get("supporting_sources") or []),
            "; ".join(m.get("contradicting_sources") or []),
        ])
    return buf.getvalue().encode("utf-8"), "text/csv; charset=utf-8", "evidence.csv"


def export_docx(report: str, title: str = "Research Report") -> Tuple[bytes, str, str]:
    from docx import Document
    from docx.shared import Pt

    doc = Document()
    doc.core_properties.title = title[:200]
    style = doc.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(10.5)

    lines = (report or "").splitlines()
    table_buffer: List[str] = []

    def _flush_table():
        if not table_buffer:
            return
        rows = []
        for row_line in table_buffer:
            cells = [c.strip() for c in row_line.strip().strip("|").split("|")]
            if all(re.fullmatch(r":?-+:?", c) for c in cells if c):
                continue
            rows.append(cells)
        table_buffer.clear()
        if not rows:
            return
        cols = max(len(r) for r in rows)
        tbl = doc.add_table(rows=len(rows), cols=cols)
        tbl.style = "Light List"
        for ri, rdata in enumerate(rows):
            for ci in range(cols):
                tbl.cell(ri, ci).text = rdata[ci] if ci < len(rdata) else ""

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("|") and "|" in stripped[1:]:
            table_buffer.append(stripped)
            continue
        _flush_table()
        if not stripped:
            continue
        if stripped == "---":
            doc.add_paragraph("_" * 50)
        elif stripped.startswith("# "):
            doc.add_heading(stripped[2:].strip(), level=1)
        elif stripped.startswith("## "):
            doc.add_heading(stripped[3:].strip(), level=2)
        elif stripped.startswith("### "):
            doc.add_heading(stripped[4:].strip(), level=3)
        elif stripped.startswith(("- ", "* ")):
            doc.add_paragraph(re.sub(r"\*\*(.*?)\*\*", r"\1", stripped[2:].strip()), style="List Bullet")
        elif stripped.startswith("> "):
            p = doc.add_paragraph()
            run = p.add_run(re.sub(r"\*\*(.*?)\*\*", r"\1", stripped[2:].strip()))
            run.italic = True
        else:
            doc.add_paragraph(re.sub(r"\*\*(.*?)\*\*", r"\1", stripped))
    _flush_table()

    out = io.BytesIO()
    doc.save(out)
    return (
        out.getvalue(),
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "research-report.docx",
    )


def _inline_md_to_html(text: str) -> str:
    escaped = html.escape(text)
    escaped = re.sub(
        r"\[([^\]]+)\]\((https?://[^\s\)]+)\)",
        r'<a href="\2">\1</a>',
        escaped,
    )
    escaped = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", escaped)
    escaped = re.sub(r"\*([^*]+)\*", r"<i>\1</i>", escaped)
    escaped = re.sub(r"`([^`]+)`", r"<code>\1</code>", escaped)
    return escaped


def _markdown_to_html(report: str, title: str) -> str:
    lines = (report or "").splitlines()
    parts: List[str] = []
    in_list = False
    table_buffer: List[str] = []

    def _close_list():
        nonlocal in_list
        if in_list:
            parts.append("</ul>")
            in_list = False

    def _flush_table():
        if not table_buffer:
            return
        rows = []
        for rl in table_buffer:
            cells = [c.strip() for c in rl.strip().strip("|").split("|")]
            if all(re.fullmatch(r":?-+:?", c) for c in cells if c):
                continue
            rows.append(cells)
        table_buffer.clear()
        if not rows:
            return
        parts.append("<table>")
        for ri, r in enumerate(rows):
            tag = "th" if ri == 0 else "td"
            parts.append("<tr>" + "".join(f"<{tag}>{_inline_md_to_html(c)}</{tag}>" for c in r) + "</tr>")
        parts.append("</table>")

    for line in lines:
        s = line.strip()
        if s.startswith("|") and "|" in s[1:]:
            _close_list()
            table_buffer.append(s)
            continue
        _flush_table()
        if not s:
            _close_list()
            continue
        if s == "---":
            _close_list()
            parts.append("<hr/>")
        elif s.startswith("# "):
            _close_list()
            parts.append(f"<h1>{_inline_md_to_html(s[2:].strip())}</h1>")
        elif s.startswith("## "):
            _close_list()
            parts.append(f"<h2>{_inline_md_to_html(s[3:].strip())}</h2>")
        elif s.startswith("### "):
            _close_list()
            parts.append(f"<h3>{_inline_md_to_html(s[4:].strip())}</h3>")
        elif s.startswith(("- ", "* ")):
            if not in_list:
                parts.append("<ul>")
                in_list = True
            parts.append(f"<li>{_inline_md_to_html(s[2:].strip())}</li>")
        elif s.startswith("> "):
            _close_list()
            parts.append(f"<blockquote>{_inline_md_to_html(s[2:].strip())}</blockquote>")
        else:
            _close_list()
            parts.append(f"<p>{_inline_md_to_html(s)}</p>")

    _close_list()
    _flush_table()

    body_html = "\n".join(parts)
    return f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8"/>
<title>{html.escape(title)}</title>
<style>
  body {{ font-family: Helvetica, Arial, sans-serif; font-size: 9.5pt; line-height: 1.45; color: #18181b; }}
  h1 {{ font-size: 16pt; color: #09090b; border-bottom: 1.5px solid #27272a; padding-bottom: 4pt; margin-top: 0; }}
  h2 {{ font-size: 12.5pt; color: #18181b; margin-top: 14pt; margin-bottom: 4pt; border-bottom: 0.5px solid #d4d4d8; padding-bottom: 2pt; }}
  h3 {{ font-size: 10.5pt; color: #27272a; margin-top: 10pt; margin-bottom: 2pt; }}
  p {{ margin: 4pt 0 6pt 0; word-wrap: break-word; overflow-wrap: anywhere; }}
  ul {{ margin: 4pt 0 8pt 14pt; padding: 0; }}
  li {{ margin-bottom: 3pt; word-wrap: break-word; }}
  blockquote {{ margin: 6pt 0; padding: 6pt 10pt; background: #f4f4f5; border-left: 3px solid #71717a; color: #27272a; }}
  table {{ width: 100%; border-collapse: collapse; margin: 8pt 0; font-size: 8.5pt; }}
  th {{ background: #f4f4f5; text-align: left; padding: 4pt 6pt; border: 0.5px solid #a1a1aa; font-weight: bold; }}
  td {{ padding: 4pt 6pt; border: 0.5px solid #d4d4d8; word-wrap: break-word; }}
  a {{ color: #1d4ed8; text-decoration: none; word-wrap: break-word; }}
  code {{ font-family: Courier, monospace; font-size: 8.5pt; background: #f4f4f5; padding: 1pt 3pt; }}
  hr {{ border: none; border-top: 0.5px solid #d4d4d8; margin: 10pt 0; }}
</style>
</head>
<body>
{body_html}
</body>
</html>"""


def export_pdf(report: str, title: str = "Research Report") -> Tuple[bytes, str, str]:
    """
    Generate a clean PDF using PyMuPDF Story API with built-in embedded fonts
    (Helvetica/Courier — zero external font warnings, full URL wrapping, tables, page breaks).
    """
    import pymupdf

    html_doc = _markdown_to_html(report, title)
    mediabox = pymupdf.paper_rect("letter")
    where = mediabox + (48, 48, -48, -48)

    out = io.BytesIO()
    writer = pymupdf.DocumentWriter(out)
    story = pymupdf.Story(html=html_doc)

    more = True
    while more:
        device = writer.begin_page(mediabox)
        more, _ = story.place(where)
        story.draw(device)
        writer.end_page()

    writer.close()
    return out.getvalue(), "application/pdf", "research-report.pdf"
