"""Resumable task execution backed by `collect_task` table."""
from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from ..db import get_engine
from ..exceptions import FatalTaskError, TushareAuthError
from ..models import CollectTask

log = logging.getLogger(__name__)


def get_done_keys(task: str, *, engine=None) -> set[str]:
    """Return keys already completed with status='ok' for `task`."""
    eng = engine or get_engine()
    with eng.connect() as c:
        rows = c.execute(
            select(CollectTask.key).where(CollectTask.task == task, CollectTask.status == "ok")
        )
        return {r[0] for r in rows}


def get_failed_keys(task: str, *, engine=None) -> list[str]:
    """Return keys currently marked status='failed' for `task`."""
    eng = engine or get_engine()
    with eng.connect() as c:
        rows = c.execute(
            select(CollectTask.key)
            .where(CollectTask.task == task, CollectTask.status == "failed")
            .order_by(CollectTask.key)
        )
        return [r[0] for r in rows]


def record_task_result(
    task: str,
    key: str,
    *,
    status: str,
    rows: int | None,
    error: str | None,
    started_at: datetime,
    finished_at: datetime,
    engine=None,
) -> None:
    """Upsert one checkpoint row into `collect_task`."""
    eng = engine or get_engine()
    stmt = insert(CollectTask).values(
        task=task,
        key=key,
        status=status,
        rows=rows,
        error=error,
        started_at=started_at,
        finished_at=finished_at,
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=["task", "key"],
        set_={
            "status": stmt.excluded.status,
            "rows": stmt.excluded.rows,
            "error": stmt.excluded.error,
            "started_at": stmt.excluded.started_at,
            "finished_at": stmt.excluded.finished_at,
        },
    )
    with eng.begin() as c:
        c.execute(stmt)


def run_resumable(
    task: str,
    keys: Sequence[str],
    worker_fn: Callable[[str], int],
    *,
    workers: int = 1,
    retry_failed_only: bool = False,
    force: bool = False,
    log_every: int = 500,
    engine=None,
) -> dict:
    """Execute `worker_fn(key) -> rows` across `keys` with DB-backed resume checkpoints.

    - Skips keys where collect_task has status='ok' unless `force=True`.
    - When `retry_failed_only=True`, runs only keys with status='failed' (filtered by `keys` if non-empty).
    - Records every attempt's status/rows/error/timestamps in `collect_task`.
    """
    unique_keys = list(dict.fromkeys(keys))
    if retry_failed_only:
        failed_all = get_failed_keys(task, engine=engine)
        if unique_keys:
            allowed = set(unique_keys)
            pending = [k for k in failed_all if k in allowed]
        else:
            pending = failed_all
        skipped = len(unique_keys) - len(pending) if unique_keys else 0
    elif force:
        pending = unique_keys
        skipped = 0
    else:
        done = get_done_keys(task, engine=engine)
        pending = [k for k in unique_keys if k not in done]
        skipped = len(unique_keys) - len(pending)

    log.info(
        "task=%s start total=%d skipped=%d pending=%d workers=%d retry_failed=%s force=%s",
        task, len(unique_keys), skipped, len(pending), workers, retry_failed_only, force,
    )

    ok_count = 0
    failed_keys: list[str] = []
    total_rows = 0
    abort_event = threading.Event()

    def _log_fatal_abort(exc: FatalTaskError) -> None:
        remaining = len(pending) - ok_count - len(failed_keys)
        if isinstance(exc, TushareAuthError):
            log.error(
                "Tushare token 失效，请续期后重跑同一命令续传 (task=%s ok=%d remaining=%d): %s",
                task, ok_count, remaining, exc,
            )
        else:
            log.error(
                "task=%s 因不可恢复错误立即中止 (ok=%d remaining=%d): %s",
                task, ok_count, remaining, exc,
            )

    def _run_one(k: str) -> tuple[str, bool | None, int | None, str | None]:
        if abort_event.is_set():
            return k, None, None, None
        started = datetime.now(timezone.utc)
        try:
            n = int(worker_fn(k))
            finished = datetime.now(timezone.utc)
            record_task_result(
                task, k, status="ok", rows=n, error=None,
                started_at=started, finished_at=finished, engine=engine,
            )
            return k, True, n, None
        except FatalTaskError:
            # Circuit-breaker: do NOT mark key failed; leave pending so rerun resumes cleanly.
            abort_event.set()
            raise
        except Exception as e:  # noqa: BLE001
            finished = datetime.now(timezone.utc)
            err_msg = f"{type(e).__name__}: {e}"[:2000]
            record_task_result(
                task, k, status="failed", rows=None, error=err_msg,
                started_at=started, finished_at=finished, engine=engine,
            )
            return k, False, None, err_msg

    if workers <= 1:
        for i, k in enumerate(pending, 1):
            try:
                _, ok, n, err = _run_one(k)
            except FatalTaskError as exc:
                _log_fatal_abort(exc)
                raise
            if ok:
                ok_count += 1
                total_rows += n or 0
            else:
                failed_keys.append(k)
                log.warning("task=%s key=%s failed: %s", task, k, (err or "")[:200])
            if log_every and i % log_every == 0:
                log.info("task=%s progress %d/%d ok=%d failed=%d rows=%d",
                         task, i, len(pending), ok_count, len(failed_keys), total_rows)
    else:
        fatal_exc: FatalTaskError | None = None
        pending_iter = iter(pending)
        completed = 0
        with ThreadPoolExecutor(max_workers=workers) as ex:
            in_flight: dict[Future, str] = {}
            for _ in range(min(workers, len(pending))):
                nxt = next(pending_iter, None)
                if nxt is None:
                    break
                in_flight[ex.submit(_run_one, nxt)] = nxt

            while in_flight:
                done_futs, _ = wait(in_flight.keys(), return_when=FIRST_COMPLETED)
                for f in done_futs:
                    in_flight.pop(f, None)
                    try:
                        k, ok, n, err = f.result()
                    except FatalTaskError as exc:
                        abort_event.set()
                        if fatal_exc is None:
                            fatal_exc = exc
                        continue
                    if ok is None:
                        continue
                    completed += 1
                    if ok:
                        ok_count += 1
                        total_rows += n or 0
                    else:
                        failed_keys.append(k)
                        log.warning("task=%s key=%s failed: %s", task, k, (err or "")[:200])
                    if log_every and completed % log_every == 0:
                        log.info("task=%s progress %d/%d ok=%d failed=%d rows=%d",
                                 task, completed, len(pending), ok_count, len(failed_keys), total_rows)

                if abort_event.is_set():
                    for f in list(in_flight.keys()):
                        if f.cancel():
                            in_flight.pop(f, None)
                    continue

                while len(in_flight) < workers:
                    nxt = next(pending_iter, None)
                    if nxt is None:
                        break
                    in_flight[ex.submit(_run_one, nxt)] = nxt

        if fatal_exc is not None:
            _log_fatal_abort(fatal_exc)
            raise fatal_exc

    log.info(
        "task=%s done skipped=%d ok=%d failed=%d rows=%d",
        task, skipped, ok_count, len(failed_keys), total_rows,
    )
    return {
        "task": task,
        "total": len(unique_keys),
        "skipped": skipped,
        "attempted": len(pending),
        "ok": ok_count,
        "failed_count": len(failed_keys),
        "failed": failed_keys,
        "rows": total_rows,
    }
