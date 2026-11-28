"""Wiki-page REST endpoints: read / delete a page.

An APIRouter (sibling of api_graph.py / api_config_router.py / api_kbs_router.py)
so api.py stays under the per-file line gate (tests/test_file_size.py). All
endpoints depend only on module-level helpers (_resolve_kb, require_bearer_token)
and page_ops — no create_app closure — so they extract cleanly. Page mutations
serialize via page_ops' own KB ingest lock, not the app's per-KB asyncio lock.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from starlette.concurrency import run_in_threadpool

from openkb.api_helpers import _resolve_kb, require_bearer_token
from openkb.api_models import (
    KbSearchHit,
    KbSearchRequest,
    KbSearchResponse,
    PageDeleteRequest,
    PageDeleteResponse,
    PageEditRequest,
    PageEditResponse,
    PageLinksRequest,
    PageLinksResponse,
    PageRequest,
    PageResponse,
)
from openkb.page_ops import delete_wiki_page, edit_wiki_page, page_link_context

pages_router = APIRouter()


def _parse_frontmatter_and_body(text: str) -> tuple[str, str, str]:
    """Return (h1_title, description, body_without_frontmatter)."""
    lines = text.splitlines()
    idx = 0
    desc = ""
    if lines and lines[0].strip() == "---":
        idx = 1
        while idx < len(lines):
            s = lines[idx].strip()
            if s == "---":
                idx += 1
                break
            if s.lower().startswith("description:"):
                desc = s.split(":", 1)[1].strip().strip('"').strip("'")
            idx += 1
    body_lines = lines[idx:]
    title = ""
    for line in body_lines[:20]:
        s = line.strip()
        if s.startswith("# "):
            title = s[2:].strip()
            break
    return title, desc, "\n".join(body_lines)


def _make_snippet(text: str, terms: list[str], fallback: str) -> str:
    lower = text.lower()
    pos = -1
    for term in terms:
        found = lower.find(term)
        if found != -1 and (pos == -1 or found < pos):
            pos = found
    if pos == -1:
        clean = " ".join(fallback.split())
        return clean[:140] + ("…" if len(clean) > 140 else "")
    start = max(0, pos - 40)
    end = min(len(text), pos + 100)
    snippet = " ".join(text[start:end].split())
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(text) else ""
    return f"{prefix}{snippet}{suffix}"


def _search_kb_wiki(kb_dir: Path, query: str, limit: int) -> list[KbSearchHit]:
    terms = [t.lower() for t in query.strip().split() if t.strip()]
    if not terms:
        return []
    wiki_dir = kb_dir / "wiki"
    if not wiki_dir.exists():
        return []

    hits: list[KbSearchHit] = []
    sections = (
        ("concepts", wiki_dir / "concepts", False),
        ("entities", wiki_dir / "entities", False),
        ("summaries", wiki_dir / "summaries", False),
        ("reports", wiki_dir / "reports", True),
    )
    for section, folder, keep_ext in sections:
        if not folder.exists():
            continue
        for md_path in sorted(folder.glob("*.md")):
            try:
                raw = md_path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            name = md_path.name if keep_ext else md_path.stem
            h1, desc, body = _parse_frontmatter_and_body(raw)
            title = h1 or name

            title_l = title.lower()
            name_l = name.lower()
            desc_l = desc.lower()
            body_l = body.lower()

            # Require every term to appear somewhere across title/name/desc/body.
            combined = f"{title_l}\n{name_l}\n{desc_l}\n{body_l}"
            if not all(t in combined for t in terms):
                continue

            score = 0
            for t in terms:
                if t in title_l:
                    score += 200 if title_l == t else 70
                if t in name_l:
                    score += 45
                if t in desc_l:
                    score += 35
                cnt = body_l.count(t)
                if cnt > 0:
                    score += min(30, 10 + cnt * 3)

            snippet = _make_snippet(body, terms, desc or body[:160])
            hits.append(
                KbSearchHit(
                    path=f"{section}/{name}",
                    section=section,
                    name=name,
                    title=title,
                    snippet=snippet,
                    score=score,
                )
            )

    hits.sort(key=lambda h: (-h.score, h.title.lower()))
    return hits[:limit]


@pages_router.post("/api/v1/page", response_model=PageResponse)
async def page_endpoint(
    request: PageRequest,
    _: None = Depends(require_bearer_token),
) -> PageResponse:
    kb_dir = _resolve_kb(request.kb)
    wiki_dir = (kb_dir / "wiki").resolve()
    rel = request.path if request.path.endswith(".md") else f"{request.path}.md"
    target = (wiki_dir / rel).resolve()
    if not target.is_relative_to(wiki_dir):
        raise HTTPException(status_code=400, detail="Invalid page path.")
    if not target.is_file():
        raise HTTPException(status_code=404, detail=f"Page not found: {request.path}")
    content = await run_in_threadpool(target.read_text, encoding="utf-8")
    return PageResponse(path=request.path, content=content)


@pages_router.post("/api/v1/page/delete", response_model=PageDeleteResponse)
async def delete_page_endpoint(
    request: PageDeleteRequest,
    _: None = Depends(require_bearer_token),
) -> PageDeleteResponse:
    kb_dir = _resolve_kb(request.kb)
    try:
        result = await run_in_threadpool(
            delete_wiki_page, kb_dir, request.path, dry_run=request.dry_run
        )
    except ValueError as exc:  # invalid/traversal-unsafe page ref
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if result["status"] == "not_found":
        raise HTTPException(status_code=404, detail=f"Page not found: {request.path}")
    return PageDeleteResponse(**result)


@pages_router.post("/api/v1/page/links", response_model=PageLinksResponse)
async def page_links_endpoint(
    request: PageLinksRequest,
    _: None = Depends(require_bearer_token),
) -> PageLinksResponse:
    kb_dir = _resolve_kb(request.kb)
    try:
        result = await run_in_threadpool(page_link_context, kb_dir, request.path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if result["status"] == "not_found":
        raise HTTPException(status_code=404, detail=f"Page not found: {request.path}")
    return PageLinksResponse(**result)


@pages_router.put("/api/v1/page", response_model=PageEditResponse)
async def edit_page_endpoint(
    request: PageEditRequest,
    _: None = Depends(require_bearer_token),
) -> PageEditResponse:
    kb_dir = _resolve_kb(request.kb)
    try:
        result = await run_in_threadpool(edit_wiki_page, kb_dir, request.path, request.content)
    except ValueError as exc:  # invalid/traversal-unsafe page ref
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if result["status"] == "not_found":
        raise HTTPException(status_code=404, detail=f"Page not found: {request.path}")
    return PageEditResponse(**result)


@pages_router.post("/api/v1/search", response_model=KbSearchResponse)
async def search_kb_endpoint(
    request: KbSearchRequest,
    _: None = Depends(require_bearer_token),
) -> KbSearchResponse:
    kb_dir = _resolve_kb(request.kb)
    hits = await run_in_threadpool(_search_kb_wiki, kb_dir, request.query, request.limit)
    return KbSearchResponse(hits=hits)

