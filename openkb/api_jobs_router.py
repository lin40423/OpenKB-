"""Background compile-job status, cancellation, and dismiss endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from openkb.api_helpers import require_bearer_token
from openkb.job_tracker import job_tracker

jobs_router = APIRouter()


@jobs_router.get("/api/v1/jobs")
async def list_jobs_endpoint(
    _: None = Depends(require_bearer_token),
) -> dict[str, Any]:
    return job_tracker.snapshot()


@jobs_router.post("/api/v1/jobs/{job_id}/cancel")
async def cancel_job_endpoint(
    job_id: str,
    _: None = Depends(require_bearer_token),
) -> dict[str, Any]:
    updated = job_tracker.request_cancel(job_id)
    if updated is None:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")
    return updated


@jobs_router.post("/api/v1/jobs/{job_id}/dismiss")
async def dismiss_job_endpoint(
    job_id: str,
    _: None = Depends(require_bearer_token),
) -> dict[str, Any]:
    if not job_tracker.dismiss_job(job_id):
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")
    return {"ok": True, "job_id": job_id}
