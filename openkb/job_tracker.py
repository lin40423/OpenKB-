"""In-memory background compile-job tracker with cooperative cancellation and
Windows desktop notifications.

Allows the frontend to display a real, fine-grained progress bar and live step
timeline that survives page navigation and full browser reloads.
"""

from __future__ import annotations

import contextvars
import logging
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_CURRENT_JOB_ID: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "openkb_current_job_id", default=None
)

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)


class JobCancelledError(Exception):
    """Raised cooperatively when a user cancels an active compile job."""


@dataclass
class JobStep:
    id: str
    label: str
    kind: str  # prepare | summary | plan | concept | entity | update | rewrite | finalize | tree
    status: str = "running"  # running | done | error | cancelled
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    elapsed_s: float | None = None
    in_tokens: int = 0
    out_tokens: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "kind": self.kind,
            "status": self.status,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "elapsed_s": round(self.elapsed_s, 1) if self.elapsed_s is not None else None,
            "in_tokens": self.in_tokens,
            "out_tokens": self.out_tokens,
        }


@dataclass
class CompileJob:
    job_id: str
    kb: str
    total_files: int
    status: str = "running"  # running | cancelling | completed | failed | cancelled
    completed_files: int = 0
    current_file_index: int = 0
    current_file: str = ""
    stage: str = "prepare"  # prepare | summary | plan | generate | finalize | done
    total_items: int = 0
    completed_items: int = 0
    steps: list[JobStep] = field(default_factory=list)
    total_in_tokens: int = 0
    total_out_tokens: int = 0
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    cancel_requested: bool = False
    dismissed: bool = False
    message: str = ""
    added_count: int = 0
    skipped_count: int = 0
    failed_count: int = 0

    def compute_percent(self) -> int:
        if self.status in ("completed",):
            return 100
        if self.total_files <= 0:
            return 0
        # Compute progress of the current file on [0.0, 1.0].
        if self.stage == "prepare":
            file_frac = 0.05
        elif self.stage == "summary":
            file_frac = 0.16
        elif self.stage == "plan":
            file_frac = 0.28
        elif self.stage == "generate":
            if self.total_items > 0:
                ratio = min(1.0, self.completed_items / self.total_items)
                file_frac = 0.30 + ratio * 0.62
            else:
                file_frac = 0.55
        elif self.stage == "finalize":
            file_frac = 0.95
        elif self.stage == "done":
            file_frac = 1.0
        else:
            file_frac = 0.10

        overall = (self.completed_files + (0.0 if self.completed_files >= self.total_files else file_frac)) / self.total_files
        pct = int(round(overall * 100))
        if self.status in ("running", "cancelling"):
            return max(2, min(99, pct))
        return max(0, min(100, pct))

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "kb": self.kb,
            "status": self.status,
            "total_files": self.total_files,
            "completed_files": self.completed_files,
            "current_file_index": self.current_file_index,
            "current_file": self.current_file,
            "stage": self.stage,
            "percent": self.compute_percent(),
            "total_items": self.total_items,
            "completed_items": self.completed_items,
            "steps": [s.to_dict() for s in self.steps[-60:]],
            "total_in_tokens": self.total_in_tokens,
            "total_out_tokens": self.total_out_tokens,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "cancel_requested": self.cancel_requested,
            "dismissed": self.dismissed,
            "message": self.message,
            "added_count": self.added_count,
            "skipped_count": self.skipped_count,
            "failed_count": self.failed_count,
        }


def _classify_step(step_name: str) -> tuple[str, str]:
    """Map compiler step_name to (kind, stage)."""
    low = step_name.lower()
    if low == "summary":
        return "summary", "summary"
    if low == "concepts-plan":
        return "plan", "plan"
    if low == "summary-rewrite":
        return "rewrite", "finalize"
    if low.startswith("entity-update:"):
        return "update", "generate"
    if low.startswith("update:"):
        return "update", "generate"
    if low.startswith("entity:"):
        return "entity", "generate"
    if low.startswith("concept:"):
        return "concept", "generate"
    if low.startswith("tree"):
        return "tree", "summary"
    return "generate", "generate"


def _extract_tokens(usage: Any) -> tuple[int, int]:
    if usage is None:
        return 0, 0
    in_tok = int(getattr(usage, "prompt_tokens", 0) or 0)
    out_tok = int(getattr(usage, "completion_tokens", 0) or 0)
    return in_tok, out_tok


def send_windows_notification(title: str, body: str) -> None:
    """Fire a non-blocking Windows desktop notification balloon (best-effort)."""
    if sys.platform != "win32":
        return

    def _worker() -> None:
        try:
            ico = Path(r"D:\OpenKB\desktop\openkb.ico")
            safe_title = title.replace("'", "''")
            safe_body = body.replace("'", "''")
            icon_expr = (
                f"New-Object System.Drawing.Icon('{str(ico)}')"
                if ico.exists()
                else "[System.Drawing.SystemIcons]::Information"
            )
            ps_script = (
                "Add-Type -AssemblyName System.Windows.Forms; "
                "Add-Type -AssemblyName System.Drawing; "
                "$n = New-Object System.Windows.Forms.NotifyIcon; "
                f"$n.Icon = {icon_expr}; "
                "$n.BalloonTipIcon = [System.Windows.Forms.ToolTipIcon]::Info; "
                f"$n.BalloonTipTitle = '{safe_title}'; "
                f"$n.BalloonTipText = '{safe_body}'; "
                "$n.Visible = $true; "
                "$n.ShowBalloonTip(5000); "
                "Start-Sleep -Milliseconds 5500; "
                "$n.Dispose();"
            )
            subprocess.Popen(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-WindowStyle",
                    "Hidden",
                    "-Command",
                    ps_script,
                ],
                creationflags=CREATE_NO_WINDOW,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception as exc:
            logger.debug("Windows notification skipped: %s", exc)

    threading.Thread(target=_worker, daemon=True).start()


class JobTracker:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._jobs: dict[str, CompileJob] = {}
        self._active_by_kb: dict[str, str] = {}
        self._order: list[str] = []

    def create_job(self, kb: str, total_files: int) -> CompileJob:
        job_id = uuid.uuid4().hex[:12]
        job = CompileJob(job_id=job_id, kb=kb, total_files=max(1, total_files))
        with self._lock:
            self._jobs[job_id] = job
            self._active_by_kb[kb] = job_id
            self._order.append(job_id)
            # Keep memory bounded to last 20 jobs.
            while len(self._order) > 20:
                old_id = self._order.pop(0)
                old = self._jobs.get(old_id)
                if old and old.status not in ("running", "cancelling"):
                    self._jobs.pop(old_id, None)
        return job

    def bind_context(self, job_id: str) -> contextvars.Token[str | None]:
        return _CURRENT_JOB_ID.set(job_id)

    def reset_context(self, token: contextvars.Token[str | None]) -> None:
        _CURRENT_JOB_ID.reset(token)

    def _resolve_active(self, job_id: str | None = None, kb: str | None = None) -> CompileJob | None:
        jid = job_id or _CURRENT_JOB_ID.get()
        if jid and jid in self._jobs:
            return self._jobs[jid]
        if kb and kb in self._active_by_kb:
            return self._jobs.get(self._active_by_kb[kb])
        # Fallback: single active running job (handles worker threads spawned by asyncio.to_thread).
        running = [j for j in self._jobs.values() if j.status in ("running", "cancelling")]
        if len(running) == 1:
            return running[0]
        return None

    def start_file(self, job_id: str, index: int, filename: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return
            job.current_file_index = index
            job.current_file = filename
            job.stage = "prepare"
            job.total_items = 0
            job.completed_items = 0
            job.steps.append(
                JobStep(
                    id=uuid.uuid4().hex[:8],
                    label=f"file: {filename}",
                    kind="prepare",
                    status="done",
                    finished_at=time.time(),
                    elapsed_s=0.0,
                )
            )

    def finish_file(self, job_id: str, status: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return
            job.completed_files = min(job.total_files, job.completed_files + 1)
            if status == "added":
                job.added_count += 1
            elif status == "skipped":
                job.skipped_count += 1
            elif status == "failed":
                job.failed_count += 1

    def set_plan_total(self, total_items: int, kb: str | None = None) -> None:
        with self._lock:
            job = self._resolve_active(kb=kb)
            if not job:
                return
            job.stage = "generate"
            job.total_items = max(0, total_items)
            job.completed_items = 0

    def step_start(self, step_name: str, kb: str | None = None) -> str | None:
        with self._lock:
            job = self._resolve_active(kb=kb)
            if not job:
                return None
            if job.cancel_requested:
                raise JobCancelledError("Compilation cancelled by user.")
            kind, stage = _classify_step(step_name)
            job.stage = stage
            sid = uuid.uuid4().hex[:8]
            job.steps.append(JobStep(id=sid, label=step_name, kind=kind, status="running"))
            return sid

    def step_end(
        self,
        step_id: str | None,
        *,
        elapsed_s: float | None = None,
        usage: Any = None,
        error: bool = False,
        kb: str | None = None,
    ) -> None:
        with self._lock:
            job = self._resolve_active(kb=kb)
            if not job or not step_id:
                return
            in_tok, out_tok = _extract_tokens(usage)
            job.total_in_tokens += in_tok
            job.total_out_tokens += out_tok
            for step in reversed(job.steps):
                if step.id == step_id:
                    step.finished_at = time.time()
                    step.elapsed_s = elapsed_s if elapsed_s is not None else (step.finished_at - step.started_at)
                    step.in_tokens = in_tok
                    step.out_tokens = out_tok
                    step.status = "error" if error else "done"
                    if step.kind in ("concept", "entity", "update"):
                        job.completed_items += 1
                    break

    def check_cancelled(self, job_id: str | None = None, kb: str | None = None) -> None:
        with self._lock:
            job = self._resolve_active(job_id=job_id, kb=kb)
            if job and job.cancel_requested:
                raise JobCancelledError("Compilation cancelled by user.")

    def request_cancel(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return None
            if job.status in ("running", "cancelling"):
                job.cancel_requested = True
                job.status = "cancelling"
                job.message = "Cancelling after current step…"
            return job.to_dict()

    def finish_job(
        self,
        job_id: str,
        *,
        status: str,
        message: str = "",
        notify: bool = True,
    ) -> None:
        title = ""
        body = ""
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return
            job.status = status
            job.stage = "done"
            job.finished_at = time.time()
            if message:
                job.message = message
            for step in job.steps:
                if step.status == "running":
                    step.status = "cancelled" if status == "cancelled" else "done"
                    step.finished_at = job.finished_at
                    step.elapsed_s = job.finished_at - step.started_at
            if self._active_by_kb.get(job.kb) == job_id:
                self._active_by_kb.pop(job.kb, None)

            elapsed = int(job.finished_at - job.started_at)
            mins, secs = divmod(max(0, elapsed), 60)
            dur = f"{mins}分{secs}秒" if mins else f"{secs}秒"
            if status == "completed":
                title = f"OpenKB 编译完成 · {job.kb}"
                body = f"新增 {job.added_count} 篇，跳过 {job.skipped_count} 篇，耗时 {dur}"
            elif status == "cancelled":
                title = f"OpenKB 已中止编译 · {job.kb}"
                body = f"已安全取消（已耗时 {dur}）"
            else:
                title = f"OpenKB 编译失败 · {job.kb}"
                body = message[:120] or f"部分或全部文件失败（耗时 {dur}）"

        if notify and title:
            send_windows_notification(title, body)

    def dismiss_job(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return False
            job.dismissed = True
            return True

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            items = [
                self._jobs[jid].to_dict()
                for jid in reversed(self._order)
                if jid in self._jobs and not self._jobs[jid].dismissed
            ]
            return {
                "server_time": time.time(),
                "jobs": items[:10],
            }


job_tracker = JobTracker()
