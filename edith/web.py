"""FastAPI app: login, search form, saved cases."""

from __future__ import annotations

import io
import json
import secrets
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from PIL import Image
from starlette.middleware.sessions import SessionMiddleware

from . import __version__
from .auth import LoginThrottle, verify_password
from .config import Settings
from .correlate import build_profile, effective_confidence
from .db import Database
from .geo import geoclip_prior, storage
from .geo.config import GeoSettings
from .geo.metadata import open_oriented
from .graph import breach_years, case_graph
from .icons import icon, paths as icon_paths
from .inputs import KINDS, TEXT_KINDS, InvalidQuery, detect_kind, normalize
from .jobs import JobRunner
from .modules import Module, all_modules, modules_for

HERE = Path(__file__).parent
PUBLIC_PATHS = {"/login", "/healthz"}


class LoginRequired(Exception):
    pass


def create_app(
    settings: Settings,
    db: Database | None = None,
    modules: list[Module] | None = None,
    inline_jobs: bool = False,
) -> FastAPI:
    problems = settings.problems()
    if problems:
        raise RuntimeError("EDITH config problems:\n  " + "\n  ".join(problems))

    db = db or Database(settings.db_path)
    modules = modules if modules is not None else all_modules()
    runner = JobRunner(db, settings, modules, inline=inline_jobs)
    throttle = LoginThrottle()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        runner.start()
        geo = GeoSettings.from_env()
        if geo.geoclip and geo.geoclip_preload and geoclip_prior.installed():
            app.state.geoclip_preload = threading.Thread(target=geoclip_prior.preload, name="geoclip-preload", daemon=True)
            app.state.geoclip_preload.start()
        yield
        runner.stop()

    app = FastAPI(title="EDITH", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.db, app.state.runner, app.state.settings = db, runner, settings
    templates = Jinja2Templates(directory=str(HERE / "templates"))
    templates.env.globals.update(version=__version__, kinds=KINDS, text_kinds=TEXT_KINDS, icon=icon, icon_paths=icon_paths)

    def case_title(case: dict) -> str:
        if case.get("kind") == "image":
            name = storage.sidecar(settings.db_path, case["query"]).get("filename")
            return name or f"photo {case['query'][:12]}"
        return case.get("query", "")

    templates.env.globals.update(case_title=case_title)
    # Links come from third-party data: only ever render http(s) ones as links.
    templates.env.tests["weblink"] = lambda u: isinstance(u, str) and u.lower().startswith(("https://", "http://"))
    app.mount("/static", StaticFiles(directory=str(HERE / "static")), name="static")

    @app.middleware("http")
    async def guard(request: Request, call_next):
        path = request.url.path
        if path not in PUBLIC_PATHS and not path.startswith("/static/"):
            if not request.session.get("user"):
                if request.method == "GET":
                    return RedirectResponse("/login", status_code=303)
                return Response("Login required", status_code=401)
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
            "frame-ancestors 'none'; form-action 'self'; base-uri 'none'"
        )
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-Content-Type-Options"] = "nosniff"
        # Opening a found profile must not tell that site where you came from.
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

    def csrf_token(request: Request) -> str:
        tok = request.session.get("csrf")
        if not tok:
            tok = request.session["csrf"] = secrets.token_urlsafe(32)
        return tok

    def check_csrf(request: Request, token: str) -> None:
        expected = request.session.get("csrf")
        if not expected or not secrets.compare_digest(expected, token or ""):
            raise HTTPException(status_code=403, detail="Form expired, reload the page and try again")

    def module_status() -> list:
        return [(m, *m.enabled(settings)) for m in modules]

    def render(request: Request, name: str, status: int = 200, **ctx) -> HTMLResponse:
        ctx.setdefault("csrf", csrf_token(request))
        return templates.TemplateResponse(request, name, ctx, status_code=status)

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    @app.get("/login", response_class=HTMLResponse)
    def login_form(request: Request):
        if request.session.get("user"):
            return RedirectResponse("/", status_code=303)
        return render(request, "login.html", error=None)

    @app.post("/login")
    def login(request: Request, username: str = Form(""), password: str = Form(""), csrf: str = Form("")):
        check_csrf(request, csrf)
        if throttle.locked():
            return render(request, "login.html", 429, error="Too many tries. Wait a few minutes.")
        ok = secrets.compare_digest(username.strip().encode(), settings.username.encode()) & verify_password(
            password, settings.password_hash
        )
        if not ok:
            throttle.fail()
            return render(request, "login.html", 401, error="Wrong username or password.")
        throttle.reset()
        request.session.clear()
        request.session["user"] = settings.username
        return RedirectResponse("/", status_code=303)

    @app.post("/logout")
    def logout(request: Request, csrf: str = Form("")):
        check_csrf(request, csrf)
        request.session.clear()
        return RedirectResponse("/login", status_code=303)

    @app.get("/", response_class=HTMLResponse)
    def home(request: Request):
        return render(request, "home.html", cases=db.list_cases(), modules=module_status(), error=None)

    @app.post("/search")
    def search(
        request: Request,
        query: str = Form(""),
        kind: str = Form("auto"),
        parent_id: int | None = Form(None),
        csrf: str = Form(""),
    ):
        check_csrf(request, csrf)
        if kind == "auto":
            kind = detect_kind(query)
        try:
            if kind not in TEXT_KINDS:
                raise InvalidQuery("Photos are added with the upload form.")
            q = normalize(kind, query, settings.default_region)
        except InvalidQuery as e:
            return render(request, "home.html", 400, cases=db.list_cases(), modules=module_status(), error=str(e))
        if not modules_for(kind, modules):
            raise HTTPException(400, "No modules handle that search type yet")
        if parent_id is not None and not db.get_case(parent_id):
            parent_id = None
        case_id = db.create_case(kind, q, parent_id)
        runner.submit_case(case_id, kind, q)
        return RedirectResponse(f"/cases/{case_id}", status_code=303)

    @app.post("/locate")
    async def locate(request: Request, file: UploadFile = File(...), note: str = Form(""), csrf: str = Form("")):
        check_csrf(request, csrf)
        max_mb = GeoSettings.from_env().upload_max_mb
        data = await file.read(max_mb * 1024 * 1024 + 1)
        try:
            sha = storage.save(settings.db_path, data, file.filename or "", note, max_mb)
        except storage.UploadError as e:
            return render(request, "home.html", 400, cases=db.list_cases(), modules=module_status(),
                          image_error=str(e), error=None)
        case_id = db.create_case("image", sha)
        if note.strip():
            db.set_note(case_id, note.strip()[:5000])
        runner.submit_case(case_id, "image", sha)
        return RedirectResponse(f"/cases/{case_id}", status_code=303)

    @app.get("/images/{sha}.jpg")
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

    def load_case(case_id: int) -> dict:
        case = db.get_case(case_id)
        if not case:
            raise HTTPException(404, "No such case")
        return case

    @app.get("/cases/{case_id}", response_class=HTMLResponse)
    def case_page(request: Request, case_id: int):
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
        active = any(j["status"] in ("queued", "running") for j in jobs)
        photo = storage.sidecar(settings.db_path, case["query"]) if case["kind"] == "image" else None
        return render(
            request,
            "case.html",
            photo=photo,
            case=case,
            jobs=jobs,
            groups=groups,
            labels=labels,
            profile=profile,
            active=active,
            graph=case_graph(case, groups, labels, profile),
            years=breach_years(groups),
        )

    @app.get("/cases/{case_id}/export.json")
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
        }
        return JSONResponse(
            json.loads(json.dumps(body, default=str)),
            headers={"Content-Disposition": f'attachment; filename="edith-case-{case_id}.json"'},
        )

    @app.post("/cases/{case_id}/note")
    def case_note(request: Request, case_id: int, note: str = Form(""), csrf: str = Form("")):
        check_csrf(request, csrf)
        load_case(case_id)
        db.set_note(case_id, note[:5000])
        return RedirectResponse(f"/cases/{case_id}", status_code=303)

    @app.post("/cases/{case_id}/rerun")
    def case_rerun(request: Request, case_id: int, csrf: str = Form("")):
        check_csrf(request, csrf)
        case = load_case(case_id)
        new_id = db.create_case(case["kind"], case["query"], case["parent_id"])
        runner.submit_case(new_id, case["kind"], case["query"])
        return RedirectResponse(f"/cases/{new_id}", status_code=303)

    @app.post("/cases/{case_id}/delete")
    def case_delete(request: Request, case_id: int, csrf: str = Form("")):
        check_csrf(request, csrf)
        case = load_case(case_id)
        db.delete_case(case_id)
        if case["kind"] == "image" and not db.cases_with_query("image", case["query"]):
            storage.delete(settings.db_path, case["query"])
        return RedirectResponse("/", status_code=303)

    return app
