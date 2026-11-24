"""The AI Workshop's JSON / SSE API, used by the Svelte wizard at /workshop/.

The SPA sends the session token in the X-Session-Token header and never
sends cookies (fetch credentials 'omit'): the template reads the
`tool_session` cookie first, and a later launch in the same browser (a
student after the teacher) overwrites it (plan §0.1). The routes read the
header only (auth.workshop_session): the cookie alone would let another
site act for the student (X3)."""

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.concurrency import run_in_threadpool

from .. import auth, db, settings_store
from ..workshop import documents, kb_client, retention, service, store
from ..workshop.assembler import ContextOverflow

router = APIRouter(prefix="/workshop/api")


def _error(status: int, code: str, message: str, **extra) -> JSONResponse:
    return JSONResponse({"detail": message, "code": code, **extra}, status_code=status)


def _consented(request: Request):
    """The session, if its user accepted the current consent notice; every
    route that stores the student's work or sends it to the model uses it."""
    session = auth.workshop_session(request)
    if not service.has_consented(session):
        raise HTTPException(status_code=403, detail="Read and accept the notice first.")
    return session


@router.get("/state")
def state(request: Request):
    session = auth.workshop_session(request)
    uid, rlid, guid = service.scope(session)
    activity = db.get_activity(rlid, guid)
    b = service.budget()
    return {
        "role": "instructor" if session["is_instructor"] else "student",
        "activity": {"title": activity["title"] if activity else None,
                     "configured": activity is not None},
        "assistant": service.assistant_view(store.get_assistant(uid, rlid, guid)),
        "turns": [service.turn_view(t) for t in store.get_turns(uid, rlid, guid)],
        "reflection": store.get_reflection(uid, rlid, guid),
        "feedback": store.latest_feedback(uid, rlid, guid),
        # Only turns of the current conversation are sent as history.
        "conversation": store.conversation(uid, rlid, guid),
        "engine": {"configured": bool(settings_store.get("engine_model"))},
        "kb": service.kb_status(uid, rlid, guid),
        "budget": {"context_tokens": b.context_tokens, "input_limit": b.input_limit,
                   "tokenizer": service.counter().name, "input_caps": service.input_caps()},
        "limits": {"document_bytes": documents.MAX_BYTES, "document_types": documents.ACCEPTED,
                   "document_chars": documents.MAX_TEXT_CHARS},
        "consent": {"version": service.CONSENT_VERSION, "accepted": service.has_consented(session),
                    "model_note": store.get_settings(rlid, guid)["consent_model_note"],
                    "retention_days": retention.retention_days(),
                    # Work stored under an earlier notice, which the student
                    # may want to delete instead of accepting the new one.
                    "has_work": store.get_assistant(uid, rlid, guid) is not None
                    or bool(store.get_turns(uid, rlid, guid, limit=1))},
    }


@router.put("/consent")
async def consent(request: Request):
    session = auth.workshop_session(request)
    body = await request.json()
    if body.get("version") != service.CONSENT_VERSION:
        return _error(409, "consent_outdated", "The notice changed; reload the page and read it again.")
    store.save_consent(*service.scope(session), service.CONSENT_VERSION)
    return {"accepted": True, "version": service.CONSENT_VERSION}


@router.put("/assistant")
async def save_assistant(request: Request):
    session = _consented(request)
    body = await request.json()
    fields = {}
    if isinstance(body.get("instructions"), str):
        fields["instructions"] = body["instructions"]
    if isinstance(body.get("tools"), list):
        fields["tools"] = [t for t in body["tools"] if isinstance(t, str)]
    if isinstance(body.get("current_step"), int) and 1 <= body["current_step"] <= 6:
        fields["current_step"] = body["current_step"]
    if isinstance(body.get("retrieval_enabled"), bool):
        # Step 3: search the step-2 document instead of sending it whole (or not).
        fields["retrieval_enabled"] = int(body["retrieval_enabled"])
    if fields:
        store.save_assistant(*service.scope(session), **fields)
    return service.assistant_view(store.get_assistant(*service.scope(session)))


def _document_view(scope) -> dict:
    """The assistant after a document change, and where its search stands."""
    return {**service.assistant_view(store.get_assistant(*scope)), "kb": service.kb_status(*scope)}


@router.post("/document")
async def upload_document(request: Request, file: UploadFile = File(...)):
    """Step 2. The text also becomes the student's knowledge base for step 3
    (T15); a new document starts out sent whole until it is connected there."""
    session = _consented(request)
    data = await file.read(documents.MAX_BYTES + 1)
    try:
        # PDF / Word conversion takes seconds: not on the event loop (X4).
        text = await run_in_threadpool(documents.extract_text, file.filename or "", data)
    except documents.DocumentError as e:
        return _error(413 if e.code == "too_large" else 422, e.code, e.message, **e.values)
    scope = service.scope(session)
    name = file.filename or "document"
    if (row := store.get_assistant(*scope)) is not None and row["document_text"] is not None:
        # The document it replaces goes from the stored requests too (X8).
        await run_in_threadpool(retention.forget_document, *scope)
    store.save_assistant(*scope, document_name=name, document_text=text,
                         document_bytes=len(data), retrieval_enabled=0)

    def index():  # blocking kb-server calls: off the event loop
        service.index_document(*scope, name, text)
        return _document_view(scope)
    return await run_in_threadpool(index)


@router.delete("/document")
def remove_document(request: Request):
    """Remove the document: its text, its knowledge base, and its text in the
    requests stored so far (X8, T24)."""
    session = auth.workshop_session(request)
    scope = service.scope(session)
    store.save_assistant(*scope, document_name=None, document_text=None,
                         document_bytes=None, retrieval_enabled=0)
    retention.drop_student_kb(*scope)
    retention.forget_document(*scope)
    return _document_view(scope)


@router.post("/me/delete")
def delete_my_work(request: Request):
    """The student deletes their work in this activity (X8). No consent
    needed: it is also how a student who no longer agrees withdraws."""
    session = auth.workshop_session(request)
    retention.delete_own_work(*service.scope(session))
    retention.forget_people()
    return {"deleted": True}


@router.get("/kb")
def kb(request: Request):
    """Step 3: where the search of the student's document stands (the wizard
    polls this while the kb-server is still splitting and embedding it)."""
    session = auth.workshop_session(request)
    return service.kb_status(*service.scope(session))


def _input_cap(body: dict) -> int | None:
    """The limit the student chose in step 5 (T18); service.budget keeps only
    the listed ones."""
    try:
        return int(body.get("input_cap") or 0) or None
    except (TypeError, ValueError):
        return None


@router.post("/preview")
async def preview(request: Request):
    session = auth.workshop_session(request)
    body = await request.json() if await request.body() else {}
    try:
        # It asks the kb-server where the document stands: in a thread (X4).
        return await run_in_threadpool(service.preview, session, str(body.get("message") or ""),
                                       "off" if body.get("rag_mode") == "off" else "on",
                                       _input_cap(body))
    except ContextOverflow as e:
        return _error(413, "context_overflow", str(e), needed=e.needed, limit=e.limit,
                      hint=service.overflow_hint(e))


@router.post("/probe")
async def probe(request: Request):
    """Step 3: what a test question retrieves from the student's document."""
    session = _consented(request)
    body = await request.json()
    query = (body.get("query") or "").strip()
    if not query:
        return _error(400, "empty", "Empty question.")
    try:
        return await run_in_threadpool(service.probe, session, query)  # the kb-server (X4)
    except service.NotReady as e:
        return _error(409, "not_ready", str(e), reason=e.reason)
    except service.RateLimited as e:
        return _error(429, "rate_limited", str(e), reason=e.reason)
    except kb_client.KbError as e:
        return _error(502, "kb_unavailable", str(e))


@router.post("/chat")
async def chat(request: Request):
    session = _consented(request)
    body = await request.json()
    message = (body.get("message") or "").strip()
    if not message:
        return _error(400, "empty", "Empty message.")
    rag_mode = "off" if body.get("rag_mode") == "off" else "on"
    try:
        # The knowledge base search and the assembly block: in a thread (X4).
        # The stream itself is async (service._chat_stream).
        stream = await run_in_threadpool(service.start_chat, session, message, rag_mode,
                                         _input_cap(body))
    except service.NotReady as e:
        return _error(409, "not_ready", str(e), reason=e.reason)
    except service.RateLimited as e:
        return _error(429, "rate_limited", str(e), reason=e.reason)
    except ContextOverflow as e:
        return _error(413, "context_overflow",
                      "This message does not fit in what the model can read, even without "
                      "the document and the earlier messages. Write a shorter message.",
                      needed=e.needed, limit=e.limit, hint=service.overflow_hint(e),
                      step5_cap=bool(service.overflow_hint(e)))
    return StreamingResponse(stream, media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/conversation/new")
def new_conversation(request: Request):
    """The turns so far stay stored but are no longer sent as history."""
    session = auth.workshop_session(request)
    return {"conversation": store.new_conversation(*service.scope(session))}


@router.put("/reflection")
async def save_reflection(request: Request):
    session = _consented(request)
    body = await request.json()
    answers = body.get("answers")
    if not isinstance(answers, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in answers.items()):
        return _error(400, "invalid", "answers must map question keys to text.")
    store.save_reflection(*service.scope(session), answers, submit=body.get("submit") is True)
    return store.get_reflection(*service.scope(session))


@router.post("/feedback")
async def feedback(request: Request):
    """Step 6: formative feedback on the submitted work (a suggestion, never a
    grade). Slow: one non-streamed call to the engine, awaited (X5)."""
    session = _consented(request)
    reflection = store.get_reflection(*service.scope(session))
    if not reflection or not reflection.get("submitted_at"):
        return _error(409, "not_submitted", "Submit the workshop first.")
    try:
        return await service.formative_feedback(session)
    except service.NotReady as e:
        return _error(409, "not_ready", str(e), reason=e.reason)
    except service.RateLimited as e:
        return _error(429, "rate_limited", str(e), reason=e.reason)


@router.get("/traces/{trace_id}")
def trace(request: Request, trace_id: int):
    session = auth.workshop_session(request)
    data = store.get_trace_for(trace_id, *service.scope(session))
    if data is None:
        return _error(404, "not_found", "No such trace.")
    # LAMB's own error text (a 422 carries a traceback) is for the logs and
    # the stored trace, not for the student (X9).
    if isinstance(data.get("error"), dict):
        data["error"].pop("detail", None)
    return data
