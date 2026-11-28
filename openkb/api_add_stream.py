"""Background upload processing and its server-sent event stream."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import AsyncIterator

from fastapi import HTTPException

from openkb.api_helpers import _add_saved_file, _model_payload, _sse, _summarize_add_results
from openkb.api_models import AddFileItem


async def _stream_add_uploads(
    kb: str,
    kb_dir: Path,
    saved_uploads: list[tuple[Path, str]],
    *,
    bundle=None,
) -> AsyncIterator[str]:
    """SSE view onto an add job that runs as an independent background task.

    The ingest loop lives in its own ``asyncio.Task`` and pushes SSE chunks
    into a queue; this generator merely relays them. If the browser leaves the
    page (aborting the fetch), Starlette cancels *this* generator but the task
    keeps compiling the remaining files — progress stays visible through
    ``GET /api/v1/jobs``. Stopping a job is an explicit, separate action
    (``POST /api/v1/jobs/{id}/cancel``).
    """
    queue: asyncio.Queue[str | None] = asyncio.Queue()

    async def _worker() -> None:
        try:
            async for chunk in _iter_add_upload_events(
                kb, kb_dir, saved_uploads, bundle=bundle
            ):
                queue.put_nowait(chunk)
        finally:
            queue.put_nowait(None)

    task = asyncio.create_task(_worker(), name=f"openkb-add-{kb}")
    _BACKGROUND_ADD_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_ADD_TASKS.discard)

    while True:
        chunk = await queue.get()
        if chunk is None:
            break
        yield chunk


# Strong references so background add tasks are not garbage-collected while
# their originating HTTP connection is gone.
_BACKGROUND_ADD_TASKS: set[asyncio.Task] = set()


async def _iter_add_upload_events(
    kb: str,
    kb_dir: Path,
    saved_uploads: list[tuple[Path, str]],
    *,
    bundle=None,
) -> AsyncIterator[str]:
    from openkb.job_tracker import JobCancelledError, job_tracker

    job = job_tracker.create_job(kb, len(saved_uploads))
    token = job_tracker.bind_context(job.job_id)
    yield _sse(
        "start",
        {"endpoint": "add", "kb": kb, "file_count": len(saved_uploads), "job_id": job.job_id},
    )
    results: list[AddFileItem] = []
    try:
        for idx, (saved_path, original_name) in enumerate(saved_uploads):
            job_tracker.check_cancelled(job.job_id)
            job_tracker.start_file(job.job_id, idx, original_name)
            yield _sse(
                "uploaded",
                {"original_name": original_name, "saved_path": str(saved_path)},
            )
            yield _sse(
                "file_start",
                {"original_name": original_name, "saved_path": str(saved_path)},
            )
            item = await _add_saved_file(
                kb_dir, saved_path, original_name, bundle=bundle, job_id=job.job_id
            )
            results.append(item)
            job_tracker.finish_file(job.job_id, item.status)
            yield _sse("file_done", _model_payload(item))
        final = _summarize_add_results(kb, results)
        job_status = "failed" if (final.added_count == 0 and final.failed_count > 0) else "completed"
        job_tracker.finish_job(job.job_id, status=job_status)
        yield _sse("final", _model_payload(final))
    except JobCancelledError:
        for saved_path, _ in saved_uploads[len(results) :]:
            saved_path.unlink(missing_ok=True)
        job_tracker.finish_job(job.job_id, status="cancelled", message="Cancelled by user.")
        yield _sse("error", {"message": "Compilation cancelled by user."})
    except HTTPException as exc:
        job_tracker.finish_job(job.job_id, status="failed", message=str(exc.detail))
        yield _sse("error", {"message": exc.detail})
    except Exception as exc:
        job_tracker.finish_job(job.job_id, status="failed", message=str(exc))
        yield _sse("error", {"message": f"Add failed: {exc}"})
    finally:
        job_tracker.reset_context(token)
    yield _sse("done", {})
