"""The engine: a JSON API that runs searches and keeps cases.

It serves no pages. The website lives on Cloudflare Pages (web/ in this repo) and
reaches this API through a Pages Function at /api/*, which adds a Cloudflare
Access service token. Three locks sit in front of every route but /healthz:

1. Cloudflare Access at the engine's hostname (service token only).
2. The Access JWT, checked again here when EDITH_ACCESS_* is set.
3. EDITH's own login: a session cookie, plus an X-CSRF-Token header on every
   request that changes something.
"""

from __future__ import annotations

import dataclasses
import io
import json
import logging
import secrets
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from PIL import Image
from pydantic import BaseModel
from starlette.middleware.sessions import SessionMiddleware

from . import __version__
from .access import HEADER as ACCESS_HEADER
from .access import AccessDenied, AccessVerifier
from .auth import LoginThrottle, verify_password
from .avatars import AvatarCache, AvatarError
from .config import Settings
from .correlate import build_profile, effective_confidence
from .db import Database
from .geo import geoclip_prior, storage
from .geo.config import GeoSettings
from .geo.metadata import open_oriented
from .graph import breach_years, case_graph
from .inputs import KINDS, TEXT_KINDS, InvalidQuery, detect_kind, normalize
from .jobs import JobRunner
from .modules import Module, all_modules, modules_for
from .profiles import ProfileKeyError, ProfileSettings, ProfileStore, open_store
from .profiles.api import candidates_json, run_guarded
from .profiles.api import router as profiles_router
from .profiles.identifiers import KINDS as PROFILE_KINDS
from .profiles.ingest import CASE_KINDS, candidates_for_case, ingest_case, profiles_for_case

log = logging.getLogger("edith.web")

# Reachable without EDITH's login (Access still applies to all but /healthz).
NO_LOGIN = {"/healthz", "/api/session", "/api/login"}
UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}

PHOTO_NOTE = (
    "Metadata and GeoCLIP run on the engine server. If Claude is on, the photo is sent to Anthropic. "
    "If Gemini is on, it goes to Google, which keeps free-tier content to improve its products. "
    "A Google Vision key also sends it to Google."
)


class LoginBody(BaseModel):
    username: str = ""
    password: str = ""


class SearchBody(BaseModel):
    query: str = ""
    kind: str = "auto"
    parent_id: int | None = None


class NoteBody(BaseModel):
    note: str = ""


class SaveBody(BaseModel):
    profile_id: str | None = None
    label: str = ""
    include_linked: bool = True


def _jsonable(obj):
    return json.loads(json.dumps(obj, default=str))


def create_app(
    settings: Settings,
    db: Database | None = None,
    modules: list[Module] | None = None,
    inline_jobs: bool = False,
    access: AccessVerifier | None = None,
    profiles: ProfileStore | None = None,
    avatars: AvatarCache | None = None,
) -> FastAPI:
    problems = settings.problems()
    if problems:
        raise RuntimeError("EDITH config problems:\n  " + "\n  ".join(problems))

    db = db or Database(settings.db_path)
    modules = modules if modules is not None else all_modules()
    runner = JobRunner(db, settings, modules, inline=inline_jobs)
    throttle = LoginThrottle()
    avatars = avatars or AvatarCache(proxy=settings.proxy)
    if access is None and settings.access_on:
        access = AccessVerifier(settings.access_team_domain, settings.access_aud)
    if access is None:
        log.warning("Cloudflare Access check is off (EDITH_ACCESS_TEAM_DOMAIN / EDITH_ACCESS_AUD not set)")

    # Saved people. With no key the store stays off (`edith/profiles/config.py`);
    # a key that doesn't match the store turns it off with the reason on show rather
    # than taking the searches down with it.
    owns_profiles = False
    profiles_off = ""
    if profiles is None:
        try:
            profile_settings = ProfileSettings.from_env()
            if profile_settings.enabled:
                profiles, owns_profiles = open_store(profile_settings), True
            else:
                profiles_off = ("Saved profiles are off: set EDITH_PROFILE_KEY "
                                "(make one with: python -m edith.profiles keygen)")
        except ProfileKeyError as e:
            profiles_off = f"Saved profiles are off: {e}"
            log.error("saved profiles are off: %s", e)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        runner.start()
        geo = GeoSettings.from_env()
        if geo.geoclip and geo.geoclip_preload and geoclip_prior.installed():
            app.state.geoclip_preload = threading.Thread(target=geoclip_prior.preload, name="geoclip-preload", daemon=True)
            app.state.geoclip_preload.start()
        yield
        runner.stop()
        if owns_profiles and profiles is not None:
            profiles.close()

    app = FastAPI(title="EDITH engine", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.db, app.state.runner, app.state.settings = db, runner, settings
    app.state.profiles, app.state.profiles_off = profiles, profiles_off

    def deny(status: int, msg: str) -> JSONResponse:
        return JSONResponse({"error": msg}, status_code=status)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        path = request.url.path
        if path != "/healthz":
            if access is not None:
                try:
                    access.verify(request.headers.get(ACCESS_HEADER))
                except AccessDenied as e:
                    return deny(403, str(e))
            if path not in NO_LOGIN and not request.session.get("user"):
                return deny(401, "Login required")
            if request.method in UNSAFE:
                expected = request.session.get("csrf")
                sent = request.headers.get("x-csrf-token", "")
                if not expected or not secrets.compare_digest(expected, sent):
                    return deny(403, "Form expired, reload the page and try again")
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        return response

    # Added after the guard so it runs first and the guard can read the session.
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.secret_key,
        session_cookie="edith_session",
        max_age=12 * 3600,
        same_site="strict",
        https_only=settings.cookie_secure,
    )

    app.include_router(profiles_router)

    def case_title(case: dict) -> str:
        if case.get("kind") == "image":
            name = storage.sidecar(settings.db_path, case["query"]).get("filename")
            return name or f"photo {case['query'][:12]}"
        return case.get("query", "")

    def module_status() -> list[dict]:
        out = []
        for m in modules:
            ok, reason = m.enabled(settings)
            out.append({"name": m.name, "label": m.label, "kinds": list(m.kinds), "on": ok, "reason": reason})
        return out

    def load_case(case_id: int) -> dict:
        case = db.get_case(case_id)
        if not case:
            raise HTTPException(404, "No such case")
        return case

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        return deny(exc.status_code, str(exc.detail))

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    @app.get("/api/session")
    def session(request: Request):
        tok = request.session.get("csrf")
        if not tok:
            tok = request.session["csrf"] = secrets.token_urlsafe(32)
        return {"user": request.session.get("user"), "csrf": tok, "version": __version__}

    @app.post("/api/login")
    def login(request: Request, body: LoginBody):
        if throttle.locked():
            return deny(429, "Too many tries. Wait a few minutes.")
        ok = secrets.compare_digest(body.username.strip().encode(), settings.username.encode()) & verify_password(
            body.password, settings.password_hash
        )
        if not ok:
            throttle.fail()
            return deny(401, "Wrong username or password.")
        throttle.reset()
        request.session.clear()
        request.session["user"] = settings.username
        request.session["csrf"] = csrf = secrets.token_urlsafe(32)
        return {"user": settings.username, "csrf": csrf}

    @app.post("/api/logout")
    def logout(request: Request):
        request.session.clear()
        return {"ok": True}

    @app.get("/api/meta")
    def meta():
        return {
            "version": __version__,
            "kinds": KINDS,
            "text_kinds": list(TEXT_KINDS),
            "modules": module_status(),
            "photo_note": PHOTO_NOTE,
            "upload_max_mb": GeoSettings.from_env().upload_max_mb,
            "profiles": {"on": profiles is not None, "reason": profiles_off},
            "profile_kinds": PROFILE_KINDS,
        }

    @app.get("/api/cases")
    def list_cases():
        cases = db.list_cases()
        for c in cases:
            c["title"] = case_title(c)
            c["active"] = bool(c["active"])
        return {"cases": cases}

    @app.post("/api/search")
    def search(body: SearchBody):
        kind = detect_kind(body.query) if body.kind == "auto" else body.kind
        try:
            if kind not in TEXT_KINDS:
                raise InvalidQuery("Photos are added with the upload form.")
            q = normalize(kind, body.query, settings.default_region)
        except InvalidQuery as e:
            return deny(400, str(e))
        if not modules_for(kind, modules):
            return deny(400, "No modules handle that search type yet")
        parent_id = body.parent_id if body.parent_id is not None and db.get_case(body.parent_id) else None
        case_id = db.create_case(kind, q, parent_id)
        runner.submit_case(case_id, kind, q)
        return {"case_id": case_id}

    @app.post("/api/locate")
    async def locate(file: UploadFile = File(...), note: str = Form("")):
        max_mb = GeoSettings.from_env().upload_max_mb
        data = await file.read(max_mb * 1024 * 1024 + 1)
        try:
            sha = storage.save(settings.db_path, data, file.filename or "", note, max_mb)
        except storage.UploadError as e:
            return deny(400, str(e))
        case_id = db.create_case("image", sha)
        if note.strip():
            db.set_note(case_id, note.strip()[:5000])
        runner.submit_case(case_id, "image", sha)
        return {"case_id": case_id}

    @app.get("/api/images/{sha}.jpg")
    def image_preview(sha: str):
        """A JPEG preview, turned upright and capped at 1600 px, of a photo you uploaded."""
        try:
            data, _ = storage.load(settings.db_path, sha)
        except storage.UploadError:
            raise HTTPException(404, "No such image")
        img = open_oriented(data).convert("RGB")
        img.thumbnail((1600, 1600), Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=85)
        return Response(buf.getvalue(), media_type="image/jpeg")

    @app.get("/api/avatars/{finding_id}/{n}.jpg")
    def avatar(finding_id: int, n: int):
        """A profile picture a finding links to, fetched here and shrunk to a 256 px JPEG (see avatars.py)."""
        f = db.get_finding(finding_id)
        urls = (f or {}).get("data", {}).get("avatars") or []
        if not f or not 0 <= n < len(urls) or not isinstance(urls[n], str):
            raise HTTPException(404, "No such picture")
        try:
            data = avatars.get(urls[n])
        except AvatarError:
            raise HTTPException(404, "Couldn't load that picture")
        return Response(data, media_type="image/jpeg")

    @app.get("/api/cases/{case_id}")
    def case_view(case_id: int):
        """Everything the case page draws: findings grouped by module, the link graph, the timeline."""
        case = load_case(case_id)
        jobs = db.jobs_for(case_id)
        profile = build_profile(db, case_id)
        labels = {m.name: m.label for m in modules}
        groups: dict[str, list[dict]] = {}
        for f in db.findings_for(case_id):
            f["effective"], f["corroborated"] = effective_confidence(f, profile)
            groups.setdefault(f["module"], []).append(f)
        order = {"high": 0, "medium": 1, "low": 2}
        for items in groups.values():
            items.sort(key=lambda f: (order[f["effective"]], f["site"].lower()))
        if "leads" in groups:  # hand-check links go last
            groups["leads"] = groups.pop("leads")
        graph = case_graph(case, groups, labels, profile)
        graph["edges"] = [
            {"a": e["a"]["id"], "b": e["b"]["id"], "x1": e["a"]["x"], "y1": e["a"]["y"],
             "x2": e["b"]["x"], "y2": e["b"]["y"], "label": e["label"]}
            for e in graph.get("edges", [])
        ]
        case["title"] = case_title(case)
        saved, candidates = [], None
        if profiles is not None and case["kind"] in CASE_KINDS:
            saved = [{"id": m.profile.id, "label": m.profile.label, "confirm": m.confirm}
                     for m in profiles_for_case(profiles, db, case_id)]
            candidates = candidates_json(candidates_for_case(profiles, db, case_id))
        body = {
            "case": case,
            "jobs": jobs,
            "groups": [{"module": m, "label": labels.get(m, m), "items": items} for m, items in groups.items()],
            "labels": labels,
            "profile": dataclasses.asdict(profile),
            "active": any(j["status"] in ("queued", "running") for j in jobs),
            "graph": graph,
            "years": breach_years(groups),
            "saved_profiles": saved,
            "candidates": candidates,
            "photo": storage.sidecar(settings.db_path, case["query"]) if case["kind"] == "image" else None,
        }
        return _jsonable(body)

    @app.get("/api/cases/{case_id}/export.json")
    def case_json(case_id: int):
        case = load_case(case_id)
        profile = build_profile(db, case_id)
        findings = db.findings_for(case_id)
        for f in findings:
            f["effective_confidence"], f["corroborated"] = effective_confidence(f, profile)
        body = {
            "case": case,
            "jobs": db.jobs_for(case_id),
            "findings": findings,
            "linked_cases": [{"id": c["id"], "kind": c["kind"], "query": c["query"]} for c in profile.cases],
            "identifiers": profile.identifiers,
            "corroborated_sites": profile.corroborated,
            "corroborated_breaches": profile.corroborated_breaches,
            "pivots": profile.pivots,
            "timeline": profile.timeline,
        }
        return JSONResponse(
            _jsonable(body),
            headers={"Content-Disposition": f'attachment; filename="edith-case-{case_id}.json"'},
        )

    @app.post("/api/cases/{case_id}/note")
    def case_note(case_id: int, body: NoteBody):
        load_case(case_id)
        db.set_note(case_id, body.note[:5000])
        return {"ok": True}

    @app.post("/api/cases/{case_id}/rerun")
    def case_rerun(case_id: int):
        case = load_case(case_id)
        new_id = db.create_case(case["kind"], case["query"], case["parent_id"])
        runner.submit_case(new_id, case["kind"], case["query"])
        return {"case_id": new_id}

    @app.post("/api/cases/{case_id}/delete")
    def case_delete(case_id: int):
        case = load_case(case_id)
        db.delete_case(case_id)
        if case["kind"] == "image" and not db.cases_with_query("image", case["query"]):
            storage.delete(settings.db_path, case["query"])
        return {"ok": True}

    @app.post("/api/cases/{case_id}/save")
    def case_save(case_id: int, body: SaveBody):
        """Save a case's search term and findings into a person, new or existing.
        Everything saved starts "unset"; marks already on the profile are kept."""
        store = profiles
        if store is None:
            return deny(503, profiles_off or "Saved profiles are off")
        case = load_case(case_id)
        if case["kind"] not in CASE_KINDS:
            return deny(400, "Only username, email, phone and name cases can be saved to a person")
        if body.profile_id:
            run_guarded(lambda: store.get_profile(body.profile_id))
            profile_id, created = body.profile_id, False
        else:
            label = body.label.strip() or case_title(case) or case["query"]
            profile_id = run_guarded(lambda: store.create_profile(label))
            created = True
        report = run_guarded(
            lambda: ingest_case(store, db, case_id, profile_id, include_linked=body.include_linked)
        )
        return {"profile_id": profile_id, "created": created, "report": dataclasses.asdict(report)}

    return app
