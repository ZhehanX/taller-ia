"""The LTI 1.1 launch endpoint — the front door.

Everything upstream of a valid session passes through here: signature
validation, user provisioning, capturing the grade-passback plumbing, and
routing instructor vs student. On a valid launch we mint a session and
redirect (303) to the right in-tool page with the session token on the URL
(the iframe-safe fallback; the cookie is set too)."""

import logging
from urllib.parse import quote

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from .. import config, db, i18n, sessions
from ..lti import validation
from ..workshop import store

logger = logging.getLogger("lti")
router = APIRouter()
templates = Jinja2Templates(directory="app/templates")


@router.post("/lti/launch")
async def lti_launch(request: Request):
    form = dict((await request.form()))
    launch_url = f"{config.PUBLIC_BASE_URL}/lti/launch"

    ok, reason = validation.validate_launch(form, launch_url)
    if not ok:
        logger.warning("Rejected LTI launch: %s", reason)
        return HTMLResponse(
            "<h1>Launch rejected</h1><p>This launch could not be verified. "
            "Check the tool's consumer key and shared secret in your LMS.</p>",
            status_code=401,
        )

    consumer_guid = form.get("tool_consumer_instance_guid", "")
    resource_link_id = form.get("resource_link_id", "")
    roles = form.get("roles", "")
    instructor = validation.is_instructor(roles)

    # Without a user id every such launch would land on the same user row and
    # share one student's work (X36). LTI 1.1 only recommends user_id, but
    # Moodle always sends it; an LMS that does not is told why.
    if not form.get("user_id", "").strip():
        logger.warning("Rejected LTI launch without user_id (link %s)", resource_link_id)
        return HTMLResponse(
            "<h1>Launch rejected</h1><p>The LMS did not say who you are (no "
            "<code>user_id</code> in the launch). Ask the administrator to let the "
            "LMS share the user id with this tool.</p>",
            status_code=400,
        )

    user_id = db.upsert_user(
        lti_user_id=form.get("user_id", ""),
        consumer_guid=consumer_guid,
        username=form.get("ext_user_username") or form.get("lis_person_sourcedid", ""),
        full_name=form.get("lis_person_name_full", ""),
        email=form.get("lis_person_contact_email_primary", ""),
    )

    # Capture grade-passback plumbing at launch: sourcedid is per-user-per-
    # link and only arrives on the launch, so this is the moment to store it.
    # Students only — the roster and gradebook are for learners, not the
    # instructor configuring the activity.
    if not instructor:
        db.upsert_enrollment(
            user_id=user_id,
            resource_link_id=resource_link_id,
            consumer_guid=consumer_guid,
            lis_result_sourcedid=form.get("lis_result_sourcedid", ""),
            lis_outcome_service_url=form.get("lis_outcome_service_url", ""),
        )
    else:
        # "Teacher first" asks whether an instructor of this activity has
        # tried it (migration 6; sessions expire, this row does not).
        db.add_instructor(user_id, resource_link_id, consumer_guid)

    token = sessions.create_session(user_id, resource_link_id, consumer_guid, instructor)

    activity = db.get_activity(resource_link_id, consumer_guid)
    reason = ""
    if instructor:
        dest = "/dashboard" if activity else "/setup"
    else:
        # A student who arrives before the instructor has configured the
        # activity gets a friendly waiting page, not an error, and the page
        # says which of the two it is waiting for (X26).
        dest, reason = ("/workshop/", "") if activity else ("/waiting", "not_configured")
        # "Teacher first": students wait until the teacher has tried it.
        if (activity and store.get_settings(resource_link_id, consumer_guid)["teacher_first"]
                and not store.teacher_has_tried(resource_link_id, consumer_guid)):
            dest, reason = "/waiting", "teacher_first"

    url = f"{dest}?session={token}" + (f"&reason={reason}" if reason else "")
    # The wizard starts in the LMS language (the old branch's decision C6).
    if locale := form.get("launch_presentation_locale", ""):
        url += f"&lang={quote(locale)}"
    response = RedirectResponse(url=url, status_code=303)
    # SameSite=None so the cookie survives the LMS iframe; Secure required
    # with SameSite=None (works once served over HTTPS, as Atenea is).
    response.set_cookie(
        "tool_session", token, httponly=True, samesite="none", secure=True,
        max_age=config.SESSION_HOURS * 3600,
    )
    return response


@router.get("/waiting", response_class=HTMLResponse)
def waiting(request: Request):
    """Where a student lands while the activity is not ready for them."""
    sessions.resolve_session(request)
    reason = request.query_params.get("reason")
    return templates.TemplateResponse(request, "waiting.html", {
        **i18n.context(request), "reason": reason if reason in ("not_configured", "teacher_first") else ""})
