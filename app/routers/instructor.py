"""Instructor-facing surfaces: first-launch setup, the dashboard (roster +
grading), and grade passback to the LMS.

taller-ia: the setup no longer picks a LAMB assistant. Every activity uses
the workshop engine set on /admin (plan T13); the teacher sets the rubric
for formative feedback, what students are told about the model, and whether
students wait until the teacher has tried the workshop.

Grades: the teacher sets every score before anything is sent. The
template's completion proposal (answered messages / min_turns) is gone: a
grade by number of messages contradicts the formative stance, and the
rubric's suggestion sits next to the grade instead (X28)."""

import json

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates

from .. import auth, db, i18n, sessions, settings_store
from ..lti import outcomes
from ..workshop import evaluation, retention, store

router = APIRouter()
templates = Jinja2Templates(directory="app/templates")

# Pages (GET) take the template's session lookup; everything that changes
# something takes the X-Session-Token header only, which the pages' scripts
# send and a form on another site cannot (auth.py, X3).


@router.get("/setup", response_class=HTMLResponse)
def setup_page(request: Request):
    session = sessions.require_instructor(request)
    rlid, guid = session["resource_link_id"], session["consumer_guid"]
    settings = store.get_settings(rlid, guid)
    words = i18n.context(request)
    # The default rubric in each language (X27); the teacher's own first.
    defaults = {lang: json.dumps(evaluation.default_rubric(lang), ensure_ascii=False, indent=2)
                for lang in i18n.LANGS}
    default = defaults[words["lang"]]
    return templates.TemplateResponse(request, "setup.html", {
        **words,
        "default_rubrics": defaults,
        "rubric_languages": [("en", "English"), ("es", "Español"), ("ca", "Català"), ("eu", "Euskara")],
        "session_token": session["token"],
        "activity": db.get_activity(rlid, guid),
        "settings": settings,
        # The engine is a deployment setting (plan T13), shown, not chosen.
        "engine": settings_store.get("engine_model"),
        "rubric_shape": evaluation.RUBRIC_SHAPE,
        "rubric_json": json.dumps(settings["rubric"], ensure_ascii=False, indent=2)
        if settings["rubric"] else default,
        "default_rubric_json": default,
        "error": None,
    })


@router.post("/setup")
async def setup_save(request: Request):
    session = auth.header_instructor(request)
    form = await request.form()
    lang = i18n.pick(request)
    try:
        rubric = evaluation.validate_rubric(json.loads(form.get("rubric") or "{}"))
    except json.JSONDecodeError as e:
        return JSONResponse({"ok": False, "error": i18n.text(lang, "setup.bad_json", error=e)},
                            status_code=400)
    except evaluation.RubricError as e:
        return JSONResponse({"ok": False, "error": i18n.text(lang, "setup.bad_rubric", error=e)},
                            status_code=400)
    rlid, guid = session["resource_link_id"], session["consumer_guid"]
    engine = settings_store.get("engine_model") or ""
    db.save_activity(
        resource_link_id=rlid,
        consumer_guid=guid,
        context_id=form.get("context_id", ""),
        context_title=form.get("context_title", ""),
        title=form.get("title") or "AI Workshop",
        # The template's column; the workshop always uses the /admin engine.
        assistant_model=engine,
        assistant_name="workshop engine",
        grading_enabled=form.get("grading_enabled") == "on",
        # The template's column, no longer used (X28): kept as it was.
        min_turns=(db.get_activity(rlid, guid) or {"min_turns": 3})["min_turns"],
        created_by=session["user_id"],
    )
    store.save_settings(rlid, guid, rubric=rubric, teacher_first=form.get("teacher_first") == "on",
                        consent_model_note=(form.get("consent_model_note") or "").strip())
    return JSONResponse({"ok": True, "redirect": f"/dashboard?session={session['token']}&lang={lang}"})


@router.get("/dashboard", response_class=HTMLResponse)
def dashboard(request: Request):
    session = sessions.require_instructor(request)
    activity = db.get_activity(session["resource_link_id"], session["consumer_guid"])
    rows = db.participants(session["resource_link_id"], session["consumer_guid"])
    people = []
    for r in rows:
        feedback = json.loads(r["feedback_json"]) if r["feedback_json"] else None
        people.append({
            **{k: r[k] for k in r.keys()},
            # A suggestion from the rubric, shown to the teacher; never sent.
            "suggested": (f"{feedback['total_score']:g} / {feedback['max_score']:g}"
                          if feedback and feedback.get("total_score") is not None
                          and feedback.get("max_score") else None),
        })
    return templates.TemplateResponse(request, "dashboard.html", {
        **i18n.context(request),
        "session_token": session["token"],
        "activity": activity,
        "people": people,
    })


@router.get("/dashboard/student/{user_id}", response_class=HTMLResponse)
def student_work(request: Request, user_id: int):
    """One student's work as the formative feedback reads it, and the
    feedback itself. Only for students enrolled in this activity."""
    session = sessions.require_instructor(request)
    rlid, guid = session["resource_link_id"], session["consumer_guid"]
    person = next((p for p in db.participants(rlid, guid) if p["user_id"] == user_id), None)
    if person is None:
        return HTMLResponse("No such student in this activity.", status_code=404)
    feedback = store.latest_feedback(user_id, rlid, guid)
    sent = store.LocalTrace().get(feedback["trace_id"]) if feedback and feedback.get("trace_id") else None
    return templates.TemplateResponse(request, "student_work.html", {
        **i18n.context(request),
        "session_token": session["token"], "person": person,
        "transcript": evaluation.build_transcript(user_id, rlid, guid),
        "feedback": feedback,
        # What the latest feedback run actually sent, cut to fit (X22, X25).
        "sent": (sent or {}).get("messages", [None, None])[1:2][0] if sent else None,
        "sent_cut": (sent or {}).get("transcript"),
    })


@router.post("/dashboard/student/{user_id}/delete")
def delete_student(request: Request, user_id: int):
    """Delete one student's data in this activity, at their request (X8):
    their work, enrollment and grade row here, then the person if nothing
    else refers to them."""
    session = auth.header_instructor(request)
    rlid, guid = session["resource_link_id"], session["consumer_guid"]
    if not any(p["user_id"] == user_id for p in db.participants(rlid, guid)):
        return JSONResponse({"error": "No such student in this activity."}, status_code=404)
    retention.delete_student(user_id, rlid, guid)
    return JSONResponse({"deleted": True})


@router.post("/dashboard/purge")
def purge(request: Request):
    """Delete everything the workshop stored for this activity's students,
    their documents' knowledge bases included. Grades and enrollments stay."""
    session = auth.header_instructor(request)
    return JSONResponse(retention.purge_activity(session["resource_link_id"], session["consumer_guid"]))


@router.post("/grades/set")
async def grades_set(request: Request):
    session = auth.header_instructor(request)
    body = await request.json()
    db.set_grade(
        user_id=int(body["user_id"]),
        resource_link_id=session["resource_link_id"],
        consumer_guid=session["consumer_guid"],
        score=float(body["score"]),
        feedback=body.get("feedback", ""),
        proposed_score=body.get("proposed_score"),
    )
    return JSONResponse({"ok": True})


@router.post("/grades/send")
def grades_send(request: Request):
    """Push every approved-but-unsent grade to the LMS via replaceResult."""
    session = auth.header_instructor(request)
    rows = db.gradable_rows(session["resource_link_id"], session["consumer_guid"])
    sent, failed = 0, []
    for r in rows:
        result = outcomes.send_grade(
            sourcedid=r["lis_result_sourcedid"],
            outcome_url=r["lis_outcome_service_url"],
            score_0_1=float(r["score"]),
            comment=r["feedback"] or "",
        )
        if result["success"]:
            db.mark_grade_sent(r["user_id"], session["resource_link_id"], session["consumer_guid"])
            sent += 1
        else:
            failed.append({"user_id": r["user_id"], "detail": result["detail"]})
    return JSONResponse({"sent": sent, "failed": failed})
