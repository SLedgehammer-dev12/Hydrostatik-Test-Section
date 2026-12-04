"""Thread-safe pafta okuma / OCR ilerleme kaydı.

Ayrıştırıcılar (`pdf_parser`, `merger`) ilerlemeyi `report_*` fonksiyonlarıyla bildirir.
Aktif iş yoksa tüm çağrılar etkisizdir; böylece CLI ve testler değişmeden çalışır.
`/api/progress/{job_id}` uç noktası anlık görüntüyü (snapshot) arayüze döndürür.
"""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Iterator

_JOB_TTL_S = 900.0
_LOCK = threading.Lock()
_JOBS: dict[str, dict[str, Any]] = {}
_CURRENT: ContextVar[str | None] = ContextVar("hydro_progress_job", default=None)


def _purge_locked(now: float) -> None:
    stale = [k for k, v in _JOBS.items() if now - v["updated_at"] > _JOB_TTL_S]
    for key in stale:
        _JOBS.pop(key, None)


def begin_job(job_id: str, file_names: list[str]) -> None:
    now = time.time()
    with _LOCK:
        _purge_locked(now)
        _JOBS[job_id] = {
            "job_id": job_id,
            "stage": "extract",
            "file_index": 0,
            "file_total": len(file_names),
            "file_name": file_names[0] if file_names else None,
            "pages_done": 0,
            "pages_total": 0,
            "engine": None,
            "orientation_deg": None,
            "started_at": now,
            "updated_at": now,
            "done": False,
        }


def _update(**fields: Any) -> None:
    job_id = _CURRENT.get()
    if not job_id:
        return
    with _LOCK:
        job = _JOBS.get(job_id)
        if job is None:
            return
        job.update(fields)
        job["updated_at"] = time.time()


@contextmanager
def job_scope(job_id: str | None) -> Iterator[None]:
    """Bu bağlamdaki (ve `run_in_threadpool` ile kopyalanan) çağrıları verilen işe bağlar."""
    if not job_id:
        yield
        return
    token = _CURRENT.set(job_id)
    try:
        yield
    finally:
        _CURRENT.reset(token)


def finish_job(job_id: str | None, stage: str = "done") -> None:
    if not job_id:
        return
    with _LOCK:
        job = _JOBS.get(job_id)
        if job is not None:
            job["stage"] = stage
            job["done"] = True
            if job["pages_total"]:
                job["pages_done"] = job["pages_total"]
            job["updated_at"] = time.time()


def report_file(index: int, name: str) -> None:
    """Yeni dosyaya geçildi (sayfa / yön bilgisi sıfırlanır)."""
    _update(file_index=index, file_name=name, pages_done=0, pages_total=0, orientation_deg=None, stage="extract")


def report_pages(done: int, total: int) -> None:
    _update(pages_done=int(done), pages_total=int(total), stage="extract")


def report_orientation(degrees: int | None) -> None:
    """Yalnızca OCR hattı gerçekten bir döndürme uyguladıysa bildirin."""
    if degrees is None:
        return
    _update(orientation_deg=int(degrees) % 360)


def report_engine(engine: str | None) -> None:
    if engine:
        _update(engine=str(engine))


def report_stage(stage: str) -> None:
    _update(stage=stage)


def snapshot(job_id: str) -> dict[str, Any] | None:
    with _LOCK:
        job = _JOBS.get(job_id)
        if job is None:
            return None
        out = dict(job)
    out["elapsed_s"] = round(max(0.0, (out["updated_at"] if out["done"] else time.time()) - out["started_at"]), 1)
    out.pop("started_at", None)
    out.pop("updated_at", None)
    return out
