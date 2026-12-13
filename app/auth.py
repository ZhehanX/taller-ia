"""Which session a request acts for, on top of the template's sessions.py
(which T7 keeps unmodified).

The template reads the session token from the `tool_session` cookie first.
That cookie is `SameSite=None` so it survives the LMS iframe, so a page on
any other site can make the browser send it with a form post. The tool's own
pages never rely on it: the SPA and the teacher pages send the token in the
`X-Session-Token` header, which a cross-site form cannot set and a
cross-site fetch cannot send without a CORS preflight the tool never allows.
So every route that changes something, and every workshop API route, takes
the session from that header alone (X3). Plain page loads (GET /setup,
/dashboard ...) keep the template's lookup: they change nothing.

Workshop API routes also enforce what the launch only redirected for (X11):
a student cannot use an activity the teacher has not set up, nor one whose
teacher wants to try it first and has not yet."""

from fastapi import HTTPException, Request

from . import db, sessions
from .workshop import store


class ApiError(Exception):
    """An error the SPA shows: a stable `code` it can translate, and an
    English `message` it falls back to (main.py turns it into JSON)."""

    def __init__(self, status: int, code: str, message: str, **extra):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.extra = extra


class _HeaderOnly:
    """The request as sessions.resolve_session sees it, without the cookie
    and the ?session= parameter: only the header is left to read."""

    def __init__(self, request: Request):
        self.cookies: dict = {}
        self.query_params: dict = {}
        self.headers = request.headers


def header_session(request: Request):
    """The session named by the X-Session-Token header, or 401 (X3)."""
    if not request.headers.get("X-Session-Token"):
        raise HTTPException(status_code=401, detail="Send the session in the X-Session-Token header.")
    return sessions.resolve_session(_HeaderOnly(request))


def header_instructor(request: Request):
    session = header_session(request)
    if not session["is_instructor"]:
        raise HTTPException(status_code=403, detail="Instructor role required.")
    return session


def workshop_session(request: Request):
    """header_session, and for a student, an activity they may use (X11)."""
    session = header_session(request)
    if session["is_instructor"]:
        return session
    rlid, guid = session["resource_link_id"], session["consumer_guid"]
    if db.get_activity(rlid, guid) is None:
        raise ApiError(409, "not_configured",
                       "Your teacher has not set up this activity yet. Come back later.")
    if store.get_settings(rlid, guid)["teacher_first"] and not store.teacher_has_tried(rlid, guid):
        raise ApiError(403, "teacher_first",
                       "Your teacher wants to try this activity first. Come back later.")
    return session
