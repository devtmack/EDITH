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
from .inputs import USERNAME_RE
from .modules import Module, modules_for

log = logging.getLogger("edith.jobs")
_STOP = object()

# Kinds whose findings name accounts worth a case of their own. Only these pivot, and a
# username case never does, so an email can't grow an endless tree of cases.
PIVOT_KINDS = ("email", "phone")
_CONFIDENCE_RANK = {"high": 0, "medium": 1, "low": 2}


class JobRunner:
    def __init__(self, db: Database, settings: Settings, modules: list[Module], inline: bool = False):
        self.db, self.settings, self.modules = db, settings, modules
        self.inline = inline  # run jobs immediately in the caller's thread (tests)
        self._q: queue.Queue = queue.Queue()
        self._threads: list[threading.Thread] = []
        self._pivot_lock = threading.Lock()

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
        try:
            self._maybe_pivot(case_id, kind, query)
        except Exception:  # a pivot must never take the worker down
            log.warning("pivot for case %s failed: %s", case_id, traceback.format_exc())

    def _pivot_candidates(self, case_id: int, query: str) -> list[str]:
        """Usernames the case found, best confidence first, each once, never the case's own query."""
        best: dict[str, tuple[int, str]] = {}
        for f in self.db.findings_for(case_id):
            if f["data"].get("lead"):  # search links and ideas are not accounts
                continue
            rank = _CONFIDENCE_RANK.get(f.get("confidence") or "medium", 3)
            for u in f["data"].get("usernames") or []:
                u = str(u).strip()
                if not u or not USERNAME_RE.match(u) or u.lower() == query.lower():
                    continue
                key = u.lower()
                if key not in best or rank < best[key][0]:
                    best[key] = (rank, u)
        return [v[1] for _k, v in sorted(best.items(), key=lambda kv: (kv[1][0], kv[0]))]

    def _maybe_pivot(self, case_id: int, kind: str, query: str) -> None:
        """One email or phone search, then a case of its own for each account it named.

        Runs when the last job of the case finishes. A username case never pivots, and a
        username already searched anywhere is never searched again.
        """
        if not self.settings.auto_pivot or kind not in PIVOT_KINDS:
            return
        with self._pivot_lock:
            if any(j["status"] in ("queued", "running") for j in self.db.jobs_for(case_id)):
                return  # more of this case's modules are still to run
            made = sum(1 for c in self.db.child_cases(case_id) if c["kind"] == "username")
            for username in self._pivot_candidates(case_id, query):
                if made >= self.settings.auto_pivot_max:
                    return
                if self.db.cases_with_query("username", username):
                    continue
                child = self.db.create_case("username", username, parent_id=case_id)
                log.info("case %s named %r: searching it as case %s", case_id, username, child)
                self.submit_case(child, "username", username)
                made += 1
