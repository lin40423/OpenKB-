"""Native MCP Server for OpenKB (stdio transport).

Exposes local OpenKB knowledge bases directly to MCP clients such as
Antigravity, Claude Desktop, and Cursor without requiring ``openkb-web`` to be
running:
- ``list_kbs``: list all local OpenKB knowledge bases and stats
- ``get_kb_index``: read a KB's ``wiki/index.md`` conceptual overview
- ``list_kb_pages``: list pages with localized H1 titles by section
- ``search_wiki``: ranked full-text + title search across compiled wiki pages
- ``read_wiki_page``: read any compiled concept, entity, summary, or report page
- ``read_source_pages``: read original source text (or page ranges for long docs)
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

from openkb.api_kbs import _list_knowledge_bases
from openkb.api_pages_router import _search_kb_wiki
from openkb.cli import get_kb_list
from openkb.config import resolve_kb_alias

mcp = FastMCP("openkb-kb")


def _resolve_kb_dir(kb: str) -> Path:
    resolved = resolve_kb_alias(kb)
    if resolved is not None and (resolved / ".openkb").exists():
        return resolved
    # Fallback: match by name from union discovery.
    discovered = _list_knowledge_bases().get("knowledge_bases", [])
    for item in discovered:
        if item.get("name") == kb:
            p = Path(item["path"])
            if p.exists():
                return p
    raise ValueError(f"Knowledge base not found: {kb}")


def _parse_page_spec(spec: str, max_page: int) -> tuple[list[int], list[int]]:
    """Parse a page spec like '1-3,5' into (valid_pages, missing_pages).

    Out-of-range pages are reported in ``missing_pages`` instead of being
    silently dropped, so callers checking citations never mistake one page's
    text for another's. Raises ValueError on malformed specs.
    """
    valid: set[int] = set()
    missing: set[int] = set()
    for part in spec.split(","):
        p = part.strip()
        if not p:
            continue
        try:
            if "-" in p:
                a_s, b_s = p.split("-", 1)
                a, b = int(a_s.strip()), int(b_s.strip())
                if a > b:
                    a, b = b, a
                requested = range(a, b + 1)
            else:
                requested = range(int(p), int(p) + 1)
        except ValueError as exc:
            raise ValueError(f"Invalid page spec segment: {p!r}") from exc
        for n in requested:
            (valid if 1 <= n <= max_page else missing).add(n)
    return sorted(valid), sorted(missing)


def _compact_ranges(nums: list[int]) -> str:
    """Render [1,2,3,7,9,10] as '1-3, 7, 9-10' (keeps long missing lists short)."""
    if not nums:
        return ""
    out: list[str] = []
    start = prev = nums[0]
    for n in nums[1:]:
        if n == prev + 1:
            prev = n
            continue
        out.append(f"{start}-{prev}" if start != prev else str(start))
        start = prev = n
    out.append(f"{start}-{prev}" if start != prev else str(start))
    return ", ".join(out)


@mcp.tool()
def list_kbs() -> dict[str, Any]:
    """List all local OpenKB knowledge bases with document and page counts."""
    data = _list_knowledge_bases()
    out: list[dict[str, Any]] = []
    for item in data.get("knowledge_bases", []):
        kb_path = Path(item["path"])
        entry: dict[str, Any] = {
            "name": item.get("name"),
            "path": str(kb_path),
            "document_count": item.get("document_count", 0),
        }
        if (kb_path / ".openkb").exists():
            inv = get_kb_list(kb_path)
            entry["concepts_count"] = len(inv.get("concepts", []))
            entry["entities_count"] = len(inv.get("entities", []))
            entry["summaries_count"] = len(inv.get("summaries", []))
        out.append(entry)
    return {"kb_root": data.get("root"), "kbs": out}


@mcp.tool()
def get_kb_index(kb: str) -> str:
    """Read a knowledge base's wiki/index.md (the full map of summaries, concepts, and entities)."""
    kb_dir = _resolve_kb_dir(kb)
    index_path = kb_dir / "wiki" / "index.md"
    if not index_path.is_file():
        return f"(index.md not found in KB '{kb}')"
    return index_path.read_text(encoding="utf-8", errors="ignore")


@mcp.tool()
def list_kb_pages(kb: str, section: str = "all") -> dict[str, Any]:
    """List compiled pages in a KB with localized titles.

    ``section`` can be ``all``, ``concepts``, ``entities``, ``summaries``, or ``reports``.
    """
    kb_dir = _resolve_kb_dir(kb)
    inv = get_kb_list(kb_dir)
    titles: dict[str, str] = inv.get("page_titles", {})
    valid = ("concepts", "entities", "summaries", "reports")
    chosen = valid if section == "all" else (section,) if section in valid else valid

    pages: list[dict[str, str]] = []
    for sec in chosen:
        for name in inv.get(sec, []):
            ref = f"{sec}/{name}"
            pages.append(
                {
                    "section": sec,
                    "path": ref,
                    "name": name,
                    "title": titles.get(ref, name),
                }
            )
    return {"kb": kb, "count": len(pages), "pages": pages}


@mcp.tool()
def search_wiki(kb: str, query: str, limit: int = 15) -> dict[str, Any]:
    """Search titles, descriptions, and body text across all compiled wiki pages in a KB."""
    kb_dir = _resolve_kb_dir(kb)
    capped = max(1, min(limit, 50))
    hits = _search_kb_wiki(kb_dir, query, capped)
    return {
        "kb": kb,
        "query": query,
        "count": len(hits),
        "hits": [h.model_dump() for h in hits],
    }


@mcp.tool()
def read_wiki_page(kb: str, path: str) -> str:
    """Read the full Markdown content of a compiled wiki page (e.g. 'concepts/cognitive-economics')."""
    kb_dir = _resolve_kb_dir(kb)
    wiki_dir = (kb_dir / "wiki").resolve()
    rel = path if path.endswith(".md") else f"{path}.md"
    target = (wiki_dir / rel).resolve()
    if not target.is_relative_to(wiki_dir):
        raise ValueError("Invalid wiki page path.")
    if not target.is_file():
        raise FileNotFoundError(f"Wiki page not found: {path}")
    return target.read_text(encoding="utf-8", errors="ignore")


@mcp.tool()
def read_source_pages(
    kb: str,
    doc_name: str,
    pages: str = "1-3",
    start_line: int = 1,
    end_line: int = 200,
) -> str:
    """Read original source text from wiki/sources/.

    For long documents (PageIndex JSON, e.g. long PDF or long Markdown book),
    specify ``pages`` such as ``"1-3"`` or ``"5,8-10"``.
    For short Markdown documents, specify ``start_line`` and ``end_line``.
    """
    kb_dir = _resolve_kb_dir(kb)
    sources_dir = (kb_dir / "wiki" / "sources").resolve()
    stem = doc_name[:-3] if doc_name.endswith(".md") else doc_name[:-5] if doc_name.endswith(".json") else doc_name

    json_target = (sources_dir / f"{stem}.json").resolve()
    if json_target.is_relative_to(sources_dir) and json_target.is_file():
        raw_pages = json.loads(json_target.read_text(encoding="utf-8", errors="ignore"))
        if not isinstance(raw_pages, list) or not raw_pages:
            return "(empty page index source)"
        total = len(raw_pages)
        wanted, missing = _parse_page_spec(pages, total)
        missing_note = (
            f"[WARNING] Requested page(s) {_compact_ranges(missing)} do not exist; "
            f"this document has pages 1-{total}."
        )
        if not wanted:
            # Never substitute other pages' text for a nonexistent page.
            raise ValueError(
                f"No requested page exists in '{stem}': requested {pages!r}, "
                f"valid range is 1-{total}."
            )
        parts: list[str] = []
        if missing:
            parts.append(missing_note)
        for idx in wanted:
            item = raw_pages[idx - 1]
            content = item.get("content", "") if isinstance(item, dict) else str(item)
            parts.append(f"=== Page {idx} / {total} ===\n{content}")
        if missing:
            parts.append(missing_note)
        return "\n\n".join(parts)

    md_target = (sources_dir / f"{stem}.md").resolve()
    if md_target.is_relative_to(sources_dir) and md_target.is_file():
        lines = md_target.read_text(encoding="utf-8", errors="ignore").splitlines()
        total_lines = len(lines)
        if start_line > total_lines or start_line < 1 and end_line < 1:
            raise ValueError(
                f"Requested lines {start_line}-{end_line} are outside '{stem}.md', "
                f"which has lines 1-{total_lines}."
            )
        s = max(1, start_line)
        e = min(total_lines, max(s, end_line))
        header = f"=== {stem}.md (lines {s}-{e} of {total_lines}) ==="
        if end_line > total_lines or start_line < 1:
            header += (
                f"\n[WARNING] Requested lines {start_line}-{end_line} were clipped to "
                f"{s}-{e}; this document has lines 1-{total_lines}."
            )
        return header + "\n" + "\n".join(lines[s - 1 : e])

    raise FileNotFoundError(f"Source document not found: {doc_name}")


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
