"""Background job queue. In-process worker threads; job state lives in SQLite.

EDITH is single-user, so a thread pool is enough. If modules ever need to run on
another machine, swap this for RQ/Celery behind the same `submit_case` call.
"""

from __future__ import annotations

import logging
import queue
import threading
import traceback

from .config import Settings
from .db import Database
from .modules import Module, modules_for

log = logging.getLogger("edith.jobs")
_STOP = object()


class JobRunner:
    def __init__(self, db: Database, settings: Settings, modules: list[Module], inline: bool = False):
        self.db, self.settings, self.modules = db, settings, modules
        self.inline = inline  # run jobs immediately in the caller's thread (tests)
        self._q: queue.Queue = queue.Queue()
        self._threads: list[threading.Thread] = []

    def start(self) -> None:
        if self.inline or self._threads:
            return
        for i in range(self.settings.workers):
            t = threading.Thread(target=self._worker, name=f"edith-worker-{i}", daemon=True)
            t.start()
            self._threads.append(t)

    def stop(self) -> None:
        for _ in self._threads:
            self._q.put(_STOP)
        for t in self._threads:
            t.join(timeout=5)
        self._threads.clear()

    def submit_case(self, case_id: int, kind: str, query: str) -> list[int]:
        job_ids = []
        for m in modules_for(kind, self.modules):
            ok, reason = m.enabled(self.settings)
            if not ok:
                job_ids.append(self.db.create_job(case_id, m.name, status="skipped", message=reason))
                continue
            job_id = self.db.create_job(case_id, m.name)
            job_ids.append(job_id)
            item = (job_id, case_id, m, query, kind)
            if self.inline:
                self._run(*item)
            else:
                self._q.put(item)
        return job_ids

    def _worker(self) -> None:
        while True:
            item = self._q.get()
            if item is _STOP:
                return
            try:
                self._run(*item)
            except Exception:  # e.g. the case was deleted mid-run; keep the worker alive
                log.warning("job %s could not be saved: %s", item[0], traceback.format_exc())
            finally:
                self._q.task_done()

    def _run(self, job_id: int, case_id: int, module: Module, query: str, kind: str) -> None:
        self.db.start_job(job_id)
        try:
            extra: dict = {}
            if module.wants_kind:
                extra["kind"] = kind
            if module.wants_cache:
                extra["cache"] = self.db
            result = module.run(query, self.settings, **extra)
        except Exception as e:  # a module failing must never take the worker down
            log.warning("module %s failed: %s", module.name, traceback.format_exc())
            self.db.finish_job(job_id, "failed", f"{type(e).__name__}: {e}"[:500])
            return
        self.db.add_findings(case_id, job_id, module.name, result.findings)
        self.db.finish_job(job_id, "done", result.message, result.stats)
