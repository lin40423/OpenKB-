"""PageIndex indexer for long documents."""

from __future__ import annotations

import json as json_mod
import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from pageindex import IndexConfig, PageIndexClient

from openkb.config import resolve_concurrency, resolve_effective_config
from openkb.tree_renderer import render_summary_md

logger = logging.getLogger(__name__)


@dataclass
class IndexResult:
    """Result of indexing a long document via PageIndex."""

    doc_id: str
    description: str
    tree: dict
    page_count: int | None = None


@dataclass
class CloudImportResult:
    """Result of importing an existing PageIndex Cloud document."""

    doc_id: str
    doc_name: str  # collision-resistant wiki slug
    name: str  # cloud display name (original filename in the cloud)
    description: str


@dataclass
class CloudImportData:
    """A fetched cloud doc + its resolved wiki name, before any KB write.

    Returned by :func:`prepare_cloud_import` so the caller can snapshot this
    doc's specific paths (O(1)) before :func:`_write_long_doc_artifacts` writes
    them — instead of copying the whole summaries/sources trees on every import.
    """

    doc_id: str
    doc_name: str  # collision-resistant wiki slug (resolved, not yet written)
    cloud_name: str  # cloud display name (original filename in the cloud)
    description: str
    tree: dict
    all_pages: list


def _cloud_display_stem(cloud_name: str, fallback: str) -> str:
    """Return a platform-independent stem for a PageIndex Cloud display name."""
    normalized = cloud_name.replace("\\", "/").rstrip("/")
    leaf = normalized.rsplit("/", 1)[-1] if normalized else ""
    return PurePosixPath(leaf).stem or fallback


def _normalize_page_content(raw_pages: Any) -> list[dict[str, Any]]:
    """Normalize PageIndex/local PDF page content into OpenKB's JSON shape."""
    if not isinstance(raw_pages, list):
        return []

    pages: list[dict[str, Any]] = []
    for index, item in enumerate(raw_pages, start=1):
        if isinstance(item, str):
            content = item.strip()
            if content:
                pages.append({"page": index, "content": content, "images": []})
            continue

        if not isinstance(item, dict):
            continue

        raw_page = item.get("page", item.get("page_number", item.get("page_num", index)))
        try:
            page_number = int(raw_page)
        except (TypeError, ValueError):
            page_number = index
        if page_number < 1:
            page_number = index

        content = item.get("content", item.get("markdown", item.get("text", "")))
        if content is None:
            content = ""
        content = str(content).strip()

        images = item.get("images", [])
        if not isinstance(images, list):
            images = []
        normalized_images = [
            image
            for image in images
            if isinstance(image, dict) and isinstance(image.get("path"), str)
        ]

        if content or normalized_images:
            pages.append(
                {
                    "page": page_number,
                    "content": content,
                    "images": normalized_images,
                }
            )

    return pages


def _get_pdf_page_count(pdf_path: Path) -> int:
    from openkb.converter import get_pdf_page_count

    return get_pdf_page_count(pdf_path)


def _convert_pdf_to_pages(pdf_path: Path, doc_name: str, images_dir: Path) -> list[dict[str, Any]]:
    from openkb.images import convert_pdf_to_pages

    return convert_pdf_to_pages(pdf_path, doc_name, images_dir)


def _write_long_doc_artifacts(
    tree: dict,
    pages: list[dict[str, Any]],
    doc_name: str,
    doc_id: str,
    kb_dir: Path,
    description: str = "",
) -> Path:
    """Write ``wiki/sources/<doc_name>.json`` + ``wiki/summaries/<doc_name>.md``.

    Returns the summary path. Shared by :func:`index_long_document` (local)
    and :func:`import_cloud_document` (cloud) so both produce identical
    artifacts. Page images, when present, are written separately by the
    caller's page extractor — this helper only persists page text + summary.
    """
    sources_dir = kb_dir / "wiki" / "sources"
    sources_dir.mkdir(parents=True, exist_ok=True)
    (sources_dir / f"{doc_name}.json").write_text(
        json_mod.dumps(pages, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    summaries_dir = kb_dir / "wiki" / "summaries"
    summaries_dir.mkdir(parents=True, exist_ok=True)
    summary_path = summaries_dir / f"{doc_name}.md"
    summary_path.write_text(
        render_summary_md(tree, doc_name, doc_id, description=description), encoding="utf-8"
    )
    return summary_path


def _build_index_config(config: dict[str, Any]) -> IndexConfig:
    """Build the PageIndex ``IndexConfig`` for local indexing.

    Forwards the KB's ``concurrency`` setting to PageIndex, which caps how many
    indexing LLM calls run at once (guarding against "too many open files" fd
    exhaustion on large documents). The value is only passed when set *and* the
    installed PageIndex's ``IndexConfig`` declares the field, so OpenKB keeps
    working against a pinned PageIndex that predates it (``IndexConfig``
    forbids unknown kwargs).
    """
    kwargs: dict[str, Any] = {
        "if_add_node_text": True,
        "if_add_node_summary": True,
        "if_add_doc_description": True,
    }
    concurrency = resolve_concurrency(config)
    if concurrency is not None:
        if "max_concurrency" in IndexConfig.model_fields:
            kwargs["max_concurrency"] = concurrency
        else:
            logger.warning(
                "config: 'concurrency' is set but the installed PageIndex "
                "version does not support it yet — ignoring it."
            )
    return IndexConfig(**kwargs)


def index_long_document(pdf_path: Path, kb_dir: Path, doc_name: str | None = None) -> IndexResult:
    """Index a long PDF document using PageIndex and write wiki pages.

    ``doc_name`` is the collision-resistant wiki name used for all written
    artifacts; defaults to the PDF's stem for backward compatibility.
    """
    source_name = doc_name or pdf_path.stem
    openkb_dir = kb_dir / ".openkb"
    config = resolve_effective_config(kb_dir)[0]

    model: str = config.get("model", "gpt-5.4")
    pageindex_api_key = os.environ.get("PAGEINDEX_API_KEY", "")

    index_config = _build_index_config(config)

    client = PageIndexClient(
        api_key=pageindex_api_key or None,
        model=model,
        storage_path=str(openkb_dir),
        index_config=index_config,
    )
    col = client.collection()

    # Add PDF (retry up to 3 times — PageIndex TOC accuracy is stochastic)
    max_retries = 3
    doc_id = None
    for attempt in range(1, max_retries + 1):
        try:
            doc_id = col.add(str(pdf_path))
            logger.info(
                "PageIndex added %s → doc_id=%s (attempt %d)", pdf_path.name, doc_id, attempt
            )
            break
        except Exception as exc:
            logger.warning(
                "PageIndex attempt %d/%d failed for %s: %s",
                attempt,
                max_retries,
                pdf_path.name,
                exc,
            )
            if attempt == max_retries:
                raise RuntimeError(
                    f"Failed to index {pdf_path.name} after {max_retries} attempts: {exc}"
                ) from exc

    # The PageIndex blob for doc_id is now durably on disk. The add mutation no
    # longer eagerly snapshots .openkb/files — it registers the new blob via
    # snapshot.track_new() only on a successful return — so if any step below
    # fails, delete the document we just added. Otherwise the blob leaks as an
    # orphan that pageindex.db (rolled back by the snapshot) no longer refs and
    # no reaper reclaims.
    try:
        # Fetch complete document (metadata + structure + text)
        doc = col.get_document(doc_id, include_text=True)
        indexed_doc_name: str = doc.get("doc_name", pdf_path.stem)
        description: str = doc.get("doc_description", "")
        structure: list = doc.get("structure", [])

        # Debug: print doc keys and page_count to diagnose get_page_content range
        logger.info("Doc keys: %s", list(doc.keys()))
        logger.info("page_count from doc: %s", doc.get("page_count", "NOT PRESENT"))

        tree = {
            "doc_name": indexed_doc_name,
            "doc_description": description,
            "structure": structure,
        }

        # Write wiki/sources/ — per-page content
        sources_dir = kb_dir / "wiki" / "sources"
        sources_dir.mkdir(parents=True, exist_ok=True)
        images_dir = sources_dir / "images" / source_name

        all_pages: list[dict[str, Any]] = []
        if pageindex_api_key:
            # Cloud mode: fetch OCR'd markdown from PageIndex. get_page_content
            # requires a page range, so pass "1-N".
            page_count = _get_pdf_page_count(pdf_path)
            try:
                all_pages = _normalize_page_content(col.get_page_content(doc_id, f"1-{page_count}"))
            except Exception as exc:
                logger.warning("Cloud get_page_content failed for %s: %s", pdf_path.name, exc)

        if not all_pages:
            if pageindex_api_key:
                logger.warning(
                    "Cloud returned no pages for %s; falling back to local pymupdf", pdf_path.name
                )
            all_pages = _normalize_page_content(
                _convert_pdf_to_pages(pdf_path, source_name, images_dir)
            )

        if not all_pages:
            raise RuntimeError(f"No page content extracted for {pdf_path.name}")

        _write_long_doc_artifacts(
            tree, all_pages, source_name, doc_id, kb_dir, description=description
        )
        return IndexResult(
            doc_id=doc_id, description=description, tree=tree, page_count=len(all_pages)
        )
    except BaseException:
        # Best-effort: remove the blob this add created. A failure here (e.g. a
        # second interrupt) only means the blob may stay orphaned — the original
        # error still propagates so the caller (mutation coordinator) rolls back
        # everything else it snapshotted.
        try:
            col.delete_document(doc_id)
        except Exception:
            logger.warning(
                "PageIndex cleanup of %s failed after error; blob may be orphaned", doc_id
            )
        raise


# PageIndex's get_page_content rejects a single page range covering more than
# this many pages (``parse_pages`` raises "Page range too large (max 1000)"),
# so cloud page fetches are windowed in chunks of this size.
_CLOUD_PAGE_WINDOW = 1000
# Safety bound on the windowed fetch (in pages) in case a backend never returns
# a short window — caps the loop at _CLOUD_PAGE_MAX / _CLOUD_PAGE_WINDOW calls.
_CLOUD_PAGE_MAX = 1_000_000


def _fetch_cloud_pages(col, doc_id: str) -> list[dict[str, Any]]:
    """Fetch all OCR pages of a cloud doc, windowing around the 1000-page cap.

    ``get_page_content`` returns the whole document and uses its ``pages`` arg
    only as a client-side filter that ``parse_pages`` caps at 1000 pages — so a
    single ``"1-<N>"`` request fails for any doc over 1000 pages. Request fixed
    ``1000``-page windows and stop as soon as a window comes back SHORT (fewer
    than a full window): PageIndex page numbers are sequential, so a short window
    means we've passed the last page. This is what makes the common (≤1000-page)
    doc a single request, while still fetching every page of a larger one — and,
    unlike bounding the loop by the tree's max page index, it never truncates a
    doc whose tree under-reports its page count (a real case: a paper whose tree
    stops a couple pages short of the references). A wide safety bound guards
    against a backend that never narrows the window.
    """
    pages: list[dict[str, Any]] = []
    start = 1
    while start <= _CLOUD_PAGE_MAX:
        window = _normalize_page_content(
            col.get_page_content(doc_id, f"{start}-{start + _CLOUD_PAGE_WINDOW - 1}")
        )
        pages.extend(window)
        if len(window) < _CLOUD_PAGE_WINDOW:
            break
        start += _CLOUD_PAGE_WINDOW
    return pages


def prepare_cloud_import(doc_id: str, kb_dir: Path, path_key: str) -> CloudImportData:
    """Fetch a PageIndex Cloud doc and resolve its wiki name WITHOUT writing.

    Cloud fetch + collision-resistant name resolution only — no KB mutation —
    so the caller knows ``doc_name`` before writing and can snapshot just this
    doc's paths instead of copying the whole summaries/sources trees. Name
    resolution reads the registry but does not mutate it.
    """
    from openkb.converter import resolve_doc_name_from_key
    from openkb.state import HashRegistry

    pageindex_api_key = os.environ.get("PAGEINDEX_API_KEY", "")
    if not pageindex_api_key:
        raise RuntimeError(
            "Importing from PageIndex Cloud requires the PAGEINDEX_API_KEY environment variable."
        )

    client = PageIndexClient(api_key=pageindex_api_key)
    col = client.collection()

    doc = col.get_document(doc_id, include_text=True)
    cloud_name: str = doc.get("doc_name") or doc_id
    description: str = doc.get("doc_description", "")
    structure: list = doc.get("structure", [])

    registry = HashRegistry(kb_dir / ".openkb" / "hashes.json")
    stem = _cloud_display_stem(cloud_name, doc_id)
    doc_name = resolve_doc_name_from_key(stem, path_key, registry)

    tree = {
        "doc_name": cloud_name,
        "doc_description": description,
        "structure": structure,
    }

    all_pages = _fetch_cloud_pages(col, doc_id)
    if not all_pages:
        raise RuntimeError(f"No page content returned from PageIndex Cloud for doc_id={doc_id}")

    return CloudImportData(
        doc_id=doc_id,
        doc_name=doc_name,
        cloud_name=cloud_name,
        description=description,
        tree=tree,
        all_pages=all_pages,
    )


def import_cloud_document(doc_id: str, kb_dir: Path, path_key: str) -> CloudImportResult:
    """Import an already-indexed PageIndex Cloud document by ``doc_id``.

    Fetches structure + OCR'd page content from the cloud (no local PDF) and
    writes the same wiki artifacts as :func:`index_long_document`. Requires
    ``PAGEINDEX_API_KEY``. ``path_key`` is the synthetic identity key
    (``pageindex-cloud:<doc_id>``) used to resolve a collision-resistant
    wiki name.

    Writes immediately. Callers that need to snapshot before writing (e.g. the
    crash-safe CLI path) should call :func:`prepare_cloud_import` then
    :func:`_write_long_doc_artifacts`, so the snapshot can cover only this
    doc's paths.
    """
    cloud = prepare_cloud_import(doc_id, kb_dir, path_key)
    _write_long_doc_artifacts(
        cloud.tree,
        cloud.all_pages,
        cloud.doc_name,
        cloud.doc_id,
        kb_dir,
        description=cloud.description,
    )
    return CloudImportResult(
        doc_id=cloud.doc_id,
        doc_name=cloud.doc_name,
        name=cloud.cloud_name,
        description=cloud.description,
    )


_SENTENCE_END_RE = re.compile(r"(?<=[。！？；!?;\n])|(?<=\.)(?=\s)")


def _split_oversized_paragraph(para: str, max_chars: int) -> list[str]:
    """Split one paragraph longer than ``max_chars``.

    OCR output often has no blank lines, so a whole chapter can arrive as a
    single "paragraph". Prefer sentence ends (Chinese and Western
    punctuation, or line breaks); fall back to a hard character cut for runs
    with no punctuation at all. Concatenating the pieces reproduces the
    original text (modulo surrounding whitespace).
    """
    pieces = [s for s in _SENTENCE_END_RE.split(para) if s]
    out: list[str] = []
    buf = ""
    for piece in pieces:
        while len(piece) > max_chars:  # no punctuation for > max_chars chars
            if buf:
                out.append(buf)
                buf = ""
            out.append(piece[:max_chars])
            piece = piece[max_chars:]
        if buf and len(buf) + len(piece) > max_chars:
            out.append(buf)
            buf = piece
        else:
            buf += piece
    if buf:
        out.append(buf)
    return [c.strip() for c in out if c.strip()]


def _split_text_into_virtual_pages(text: str, max_chars: int = 3200) -> list[str]:
    """Split a long section into virtual pages of at most ``max_chars``.

    Paragraph boundaries are preferred; a single paragraph that alone exceeds
    the limit is further split by sentence, then by characters.
    """
    stripped = text.strip()
    if not stripped:
        return []
    if len(stripped) <= max_chars:
        return [stripped]
    paragraphs: list[str] = []
    for para in stripped.split("\n\n"):
        p = para.strip()
        if not p:
            continue
        if len(p) > max_chars:
            paragraphs.extend(_split_oversized_paragraph(p, max_chars))
        else:
            paragraphs.append(p)
    chunks: list[str] = []
    buf: list[str] = []
    buf_len = 0
    for p in paragraphs:
        if buf and buf_len + len(p) + 2 > max_chars:
            chunks.append("\n\n".join(buf))
            buf = [p]
            buf_len = len(p)
        else:
            buf.append(p)
            buf_len += len(p) + (2 if buf_len else 0)
    if buf:
        chunks.append("\n\n".join(buf))
    return chunks or [stripped]


def _parse_markdown_tree(
    markdown: str,
    fallback_title: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Build a PageIndex-compatible heading tree and sequential virtual pages."""
    import re

    heading_re = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
    lines = markdown.splitlines()

    # Strip optional YAML frontmatter before parsing headings.
    start_idx = 0
    if lines and lines[0].strip() == "---":
        for i in range(1, min(len(lines), 60)):
            if lines[i].strip() == "---":
                start_idx = i + 1
                break

    flat_sections: list[dict[str, Any]] = []
    cur_level = 1
    cur_title = fallback_title
    cur_lines: list[str] = []
    in_fence = False
    saw_heading = False

    def _flush() -> None:
        body = "\n".join(cur_lines).strip()
        if saw_heading or body:
            flat_sections.append({"level": cur_level, "title": cur_title, "body": body})

    for line in lines[start_idx:]:
        stripped = line.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            cur_lines.append(line)
            continue
        if not in_fence:
            m = heading_re.match(line)
            if m:
                if saw_heading or any(x.strip() for x in cur_lines):
                    _flush()
                saw_heading = True
                cur_level = len(m.group(1))
                cur_title = m.group(2).strip()
                cur_lines = []
                continue
        cur_lines.append(line)
    _flush()

    pages: list[dict[str, Any]] = []

    def _add_pages_for(title: str, body: str) -> tuple[int, int]:
        full = f"## {title}\n\n{body}".strip() if body else f"## {title}"
        chunks = _split_text_into_virtual_pages(full)
        start_p = len(pages) + 1
        for chunk in chunks:
            pages.append({"page": len(pages) + 1, "content": chunk, "images": []})
        end_p = max(start_p, len(pages))
        return start_p, end_p

    if not saw_heading:
        chunks = _split_text_into_virtual_pages(markdown, max_chars=2400)
        nodes: list[dict[str, Any]] = []
        for idx, chunk in enumerate(chunks, start=1):
            pages.append({"page": idx, "content": chunk, "images": []})
            nodes.append(
                {
                    "title": f"{fallback_title} (Part {idx})",
                    "start_index": idx,
                    "end_index": idx,
                    "summary": "",
                    "nodes": [],
                    "_body": chunk,
                }
            )
        return nodes, pages

    # Build nested tree from flat heading sections using a level stack.
    roots: list[dict[str, Any]] = []
    stack: list[tuple[int, dict[str, Any]]] = []
    for sec in flat_sections:
        lvl = sec["level"]
        title = sec["title"]
        body = sec["body"]
        node: dict[str, Any] = {
            "title": title,
            "start_index": 0,
            "end_index": 0,
            "summary": "",
            "nodes": [],
            "_body": body,
        }
        if body or not stack:
            sp, ep = _add_pages_for(title, body)
            node["start_index"] = sp
            node["end_index"] = ep
        else:
            # Heading-only container node: start/end will be derived from children.
            node["start_index"] = len(pages) + 1
            node["end_index"] = len(pages) + 1

        while stack and stack[-1][0] >= lvl:
            stack.pop()
        if stack:
            stack[-1][1]["nodes"].append(node)
        else:
            roots.append(node)
        stack.append((lvl, node))

    if not pages:
        pages.append({"page": 1, "content": markdown.strip() or fallback_title, "images": []})

    max_page = len(pages)

    def _fix_ranges(node: dict[str, Any]) -> tuple[int, int]:
        children = node.get("nodes") or []
        if not children:
            s = min(max(1, int(node["start_index"] or 1)), max_page)
            e = min(max(s, int(node["end_index"] or s)), max_page)
            node["start_index"] = s
            node["end_index"] = e
            return s, e
        c_starts: list[int] = []
        c_ends: list[int] = []
        for ch in children:
            cs, ce = _fix_ranges(ch)
            c_starts.append(cs)
            c_ends.append(ce)
        own_has_text = bool(node.get("_body"))
        s = min([node["start_index"], *c_starts]) if own_has_text else min(c_starts)
        e = max([node["end_index"], *c_ends]) if own_has_text else max(c_ends)
        node["start_index"] = min(max(1, s), max_page)
        node["end_index"] = min(max(node["start_index"], e), max_page)
        return node["start_index"], node["end_index"]

    for r in roots:
        _fix_ranges(r)

    return roots, pages


def _summarize_markdown_tree(
    roots: list[dict[str, Any]],
    pages: list[dict[str, Any]],
    doc_name: str,
    model: str,
    language: str,
    api_key: str | None,
    api_base: str | None,
    max_workers: int = 4,
) -> str:
    """Populate concise LLM summaries on tree nodes and return overall description."""
    from concurrent.futures import ThreadPoolExecutor

    import litellm

    flat_nodes: list[dict[str, Any]] = []

    def _collect(nodes: list[dict[str, Any]]) -> None:
        for n in nodes:
            flat_nodes.append(n)
            if n.get("nodes"):
                _collect(n["nodes"])

    _collect(roots)

    def _fallback_text(node: dict[str, Any]) -> str:
        body = (node.get("_body") or "").strip()
        if not body:
            s = int(node.get("start_index") or 1)
            e = int(node.get("end_index") or s)
            joined = " ".join(p["content"] for p in pages[s - 1 : min(e, s + 1)])
            body = joined.strip()
        clean = " ".join(body.split())
        return clean[:180] + ("…" if len(clean) > 180 else "")

    def _summarize_one(node: dict[str, Any]) -> None:
        from openkb.job_tracker import job_tracker

        job_tracker.check_cancelled()
        title = node.get("title", "")
        step_id = job_tracker.step_start(f"tree: {title[:36]}")
        s = int(node.get("start_index") or 1)
        e = int(node.get("end_index") or s)
        excerpt = "\n\n".join(p["content"] for p in pages[s - 1 : min(e, s + 2)])[:3500]
        if not excerpt.strip():
            node["summary"] = title
            job_tracker.step_end(step_id, elapsed_s=0.0)
            return
        prompt = (
            f"Summarize the following section '{title}' in 1-2 concise sentences in {language}. "
            "Preserve key legal/academic terms, case names, and core arguments. Output ONLY the summary.\n\n"
            f"{excerpt}"
        )
        kwargs: dict[str, Any] = {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": 200,
            "timeout": 45,
        }
        if api_key:
            kwargs["api_key"] = api_key
        if api_base:
            kwargs["api_base"] = api_base
        t0 = __import__("time").time()
        try:
            resp = litellm.completion(**kwargs)
            content = (resp.choices[0].message.content or "").strip()
            node["summary"] = content or _fallback_text(node)
            job_tracker.step_end(step_id, elapsed_s=__import__("time").time() - t0, usage=resp.usage)
        except Exception as exc:
            logger.warning("Markdown tree node summary failed for '%s': %s", title, exc)
            node["summary"] = _fallback_text(node)
            job_tracker.step_end(step_id, elapsed_s=__import__("time").time() - t0, error=True)
        job_tracker.check_cancelled()

    # Cap concurrent LLM calls and gracefully summarize up to 80 nodes with LLM.
    llm_nodes = flat_nodes[:80]
    with ThreadPoolExecutor(max_workers=max(1, min(max_workers, 6))) as pool:
        list(pool.map(_summarize_one, llm_nodes))
    for n in flat_nodes[80:]:
        n["summary"] = _fallback_text(n)

    # Strip private _body helper field before persisting.
    for n in flat_nodes:
        n.pop("_body", None)

    toc_preview = "\n".join(
        f"- {n['title']} (pages {n['start_index']}-{n['end_index']}): {n['summary'][:120]}"
        for n in flat_nodes[:25]
    )
    desc_prompt = (
        f"Write a concise 1-sentence overall description of the document '{doc_name}' in {language}, "
        f"based on its table of contents below. Output ONLY the description.\n\n{toc_preview}"
    )
    kwargs = {
        "model": model,
        "messages": [{"role": "user", "content": desc_prompt}],
        "max_tokens": 160,
        "timeout": 45,
    }
    if api_key:
        kwargs["api_key"] = api_key
    if api_base:
        kwargs["api_base"] = api_base
    try:
        resp = litellm.completion(**kwargs)
        desc = (resp.choices[0].message.content or "").strip()
        if desc:
            return desc
    except Exception as exc:
        logger.warning("Markdown doc description generation failed: %s", exc)
    return flat_nodes[0]["summary"] if flat_nodes else doc_name


def index_long_markdown(
    md_path: Path,
    kb_dir: Path,
    doc_name: str | None = None,
    bundle: Any | None = None,
) -> IndexResult:
    """Index a long Markdown document into a PageIndex-compatible heading tree."""
    source_name = doc_name or md_path.stem
    config = resolve_effective_config(kb_dir)[0]
    model: str = str(config.get("model", "gpt-5.4"))
    language: str = str(config.get("language", "en"))
    concurrency = resolve_concurrency(config) or 4

    api_key = getattr(bundle, "api_key", None) or os.environ.get("LLM_API_KEY") or os.environ.get("OPENAI_API_KEY")
    api_base = getattr(bundle, "openai_api_base", None) or os.environ.get("OPENAI_API_BASE")

    markdown = md_path.read_text(encoding="utf-8", errors="ignore")
    roots, pages = _parse_markdown_tree(markdown, fallback_title=source_name)
    description = _summarize_markdown_tree(
        roots,
        pages,
        doc_name=source_name,
        model=model,
        language=language,
        api_key=api_key,
        api_base=api_base,
        max_workers=concurrency,
    )

    doc_id = f"mdtree_{source_name}"
    tree = {
        "doc_name": source_name,
        "doc_description": description,
        "structure": roots,
    }
    _write_long_doc_artifacts(tree, pages, source_name, doc_id, kb_dir, description=description)
    logger.info(
        "Long Markdown tree indexed %s -> %d virtual pages, %d top-level sections",
        md_path.name,
        len(pages),
        len(roots),
    )
    return IndexResult(doc_id=doc_id, description=description, tree=tree, page_count=len(pages))

