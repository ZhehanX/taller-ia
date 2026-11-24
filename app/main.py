"""taller-ia — the AI Workshop as an LTI 1.1 tool, built on lamb-tool-template.

Request lifecycle (see docs/anatomy.md):
  LMS  --POST /lti/launch-->  validate  -->  user + session  -->  redirect
       student  --> /workshop/  (the AI Workshop wizard, a Svelte SPA)
       instructor --> /setup (first time) or /dashboard
       instructor --> POST /grades/send  --> replaceResult to the LMS
"""

import asyncio
import logging
import os
import re
from contextlib import asynccontextmanager

import anyio

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import MutableHeaders

from . import auth, db, lamb_client, settings_store
from .routers import lti_launch, instructor, admin, workshop
from .workshop import documents, kb_client, retention

# The workshop wizard: the Svelte SPA built into frontend/build (npm run build).
WORKSHOP_SPA = os.getenv("WORKSHOP_SPA_DIR", "frontend/build")


def _more_threads() -> None:
    """Routes declared with `def`, and the blocking parts of the async ones
    (kb-server calls, document conversion), run in anyio's thread pool, 40
    threads by default. Model calls hold none any more (X5), but a slow
    kb-server can still fill it; WORKSHOP_THREADS sets its size."""
    try:
        threads = int(os.getenv("WORKSHOP_THREADS", "100"))
    except ValueError:
        threads = 100
    anyio.to_thread.current_default_thread_limiter().total_tokens = max(threads, 1)


async def _daily() -> None:
    """Retention (retention.daily): now, then once a day. Without
    WORKSHOP_RETENTION_DAYS the sweep deletes no work, but expired sessions,
    forgotten people and the kb-server deletions still pending are handled."""
    while True:
        try:
            await asyncio.to_thread(retention.daily)
        except Exception:  # a failed sweep must not stop the next one
            logging.getLogger("workshop.retention").exception("retention sweep failed")
        await asyncio.sleep(24 * 3600)


@asynccontextmanager
async def lifespan(app):
    """Startup and shutdown (FastAPI's lifespan; on_event is deprecated)."""
    hide_session_tokens()  # again, in case logging was configured after import
    db.init_db()
    # First-boot convenience: seed runtime settings from the environment if
    # present. Once set via /admin, stored values win. See settings_store.
    settings_store.seed_from_env()
    _more_threads()
    task = asyncio.create_task(_daily())
    try:
        yield
    finally:
        task.cancel()


app = FastAPI(title="taller-ia", docs_url=None, redoc_url=None, lifespan=lifespan)

# --- session tokens out of logs and referrers (X10) ---------------------------------
# The LTI launch redirects with ?session=<token> (the template's iframe-safe
# fallback), and the teacher pages link with it. Possession of the token is
# the session, so it must not be written to the access log nor sent to
# another site in a Referer header.
_SESSION_IN_URL = re.compile(r"((?:^|[?&])session=)[^&\s]*")


class HideSessionTokens(logging.Filter):
    """uvicorn's access log line carries the path with its query."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(_SESSION_IN_URL.sub(r"\1[hidden]", a) if isinstance(a, str) else a
                                for a in record.args)
        return True


def hide_session_tokens() -> None:
    access = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, HideSessionTokens) for f in access.filters):
        access.addFilter(HideSessionTokens())


hide_session_tokens()


class NoReferrer:
    """Referrer-Policy: no-referrer on every response. Plain ASGI, so the
    chat stream still sees the client go away (T21)."""

    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.inner(scope, receive, send)

        async def send_with_policy(message):
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message).setdefault("Referrer-Policy", "no-referrer")
            await send(message)
        await self.inner(scope, receive, send_with_policy)


app.add_middleware(NoReferrer)


class UploadLimit:
    """Refuse a document upload by its Content-Length, before it is read
    (X32). FastAPI reads the whole request before the route runs, so the
    route's own size check came after the bytes had arrived; without a length
    the request is refused (411), which no browser sends for a form."""

    PATH = "/workshop/api/document"
    # The file plus the multipart framing around it.
    LIMIT = documents.MAX_BYTES + 64 * 1024

    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["method"] == "POST" and scope["path"] == self.PATH:
            length = dict(scope["headers"]).get(b"content-length")
            status = None
            if length is None:
                status, code, message = 411, "length_required", "Send the file with its length."
            elif not length.isdigit() or int(length) > self.LIMIT:
                status, code, message = 413, "too_large", (
                    f"The file is larger than {documents.MAX_BYTES // (1024 * 1024)} MB.")
            if status:
                response = JSONResponse({"detail": message, "code": code,
                                         "mb": documents.MAX_BYTES // (1024 * 1024)}, status_code=status)
                return await response(scope, receive, send)
        await self.inner(scope, receive, send)


app.add_middleware(UploadLimit)


@app.exception_handler(auth.ApiError)
async def _api_error(request, e: auth.ApiError) -> JSONResponse:
    # The shape every workshop API error has: an English message the SPA can
    # fall back to, and a code it translates.
    return JSONResponse({"detail": e.message, "code": e.code, **e.extra}, status_code=e.status)


@app.get("/healthz")
def healthz(deep: bool = False) -> JSONResponse:
    """For the container's HEALTHCHECK: the database answers (X40). With
    ?deep=1, also whether LAMB and the kb-server answer, for whoever runs the
    tool; a 503 says which failed. A service not configured is not a failure
    of the tool (the admin has not set it yet)."""
    checks = {}
    try:
        with db.get_conn() as conn:
            conn.execute("SELECT 1").fetchone()
        checks["database"] = "ok"
    except Exception as e:  # noqa: BLE001 - any failure is the answer
        checks["database"] = f"failed: {type(e).__name__}"
    if deep:
        checks["lamb"] = lamb_client.ping()
        checks["kb_server"] = kb_client.ping()
    ok = all(v in ("ok", "not configured") for v in checks.values())
    return JSONResponse({"status": "ok" if ok else "failing", "checks": checks},
                        status_code=200 if ok else 503)


app.include_router(admin.router)
app.include_router(lti_launch.router)
# The template's /chat and /chat/send are gone (X2): students use the workshop,
# and /chat/send skipped consent, the rate limit, the context budget, the
# "[Ollama Error]" check and the retention sweep.
app.include_router(instructor.router)
app.include_router(workshop.router)  # before the SPA mount, which also starts with /workshop

app.mount("/static", StaticFiles(directory="app/static"), name="static")
if os.path.isdir(WORKSHOP_SPA):
    app.mount("/workshop", StaticFiles(directory=WORKSHOP_SPA, html=True), name="workshop")
