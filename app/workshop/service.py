"""The wizard's server side: turning stored state into a request, and the
chat turn itself.

A chat turn (plan Phase 5 step 3, Phase 6):
  1. assemble the request from the student's assistant + history (T3)
  2. send the `observability` "request" frame BEFORE calling LAMB, so the
     panel shows the input while the model is still thinking
  3. relay the answer from LAMB as content chunks
  4. if the model wrote a tool call (text protocol, T4): stop reading, run
     the tool, send `tool_event` frames, and call LAMB again with the call
     and its result appended — at most MAX_TOOL_ROUNDS times
  5. store the turn and its trace (with the model LAMB reported), and send
     the "result" frame
A failure (LambError, including the wrapped "[Ollama Error]" answers) ends
the stream with an `error` frame and is stored as a failed turn, which never
becomes history the model sees again.

The stream is an async generator and LAMB is read with an async client (X6):
when the student presses Stop the browser drops the connection, Starlette
cancels the stream, the connection to LAMB is closed at once and the turn is
stored as `aborted`. A sync generator ran in a thread that stayed blocked in
LAMB's read until the model had finished, and was never closed. Waiting for
the model then holds no thread either (X5), and at most
WORKSHOP_MAX_MODEL_CALLS requests go to the model at once; the others wait
in the tool, and the student is told (`queue` frame).

The tool rounds become history for later turns too (T16): each call as the
model wrote it and each result as it went back, then the model's last reply.
The chat shows what the student saw, stored apart."""

import asyncio
import contextlib
import json
import logging
import os
from datetime import datetime, timedelta, timezone

import anyio

from .. import lamb_client, settings_store
from ..lamb_client import LambError
from . import evaluation, frames, kb_client, retention, store, tools
from .assembler import AssistantConfig, Budget, ContextOverflow, Document, ToolRound, build
from .text_tools import CALL_START, TextToolProtocol, may_become_call
from .tokens import TokenCounter

logger = logging.getLogger("workshop")

DEFAULT_CONTEXT_TOKENS = 32768
# Version of the consent notice (frontend workshop.consent_* strings). Bump it
# when what students are told changes materially, so they are asked again.
# 2026-11-24 (T24): removing the document also removes it from the stored
# requests; the student can delete their work; name and email are stored.
CONSENT_VERSION = "taller-ia-2026-11-24"
MAX_TOOL_ROUNDS = 3
# Every call format starts with this ("<tool name=" and "<tool_call>").
CALL_MARKER = "<tool"

traces = store.LocalTrace()
# tag (default) or qwen; see text_tools.py. On qwen3.5:9b both reached 10/10
# correct calls, and qwen answered about four times faster (Phase 6, §9).
protocol = TextToolProtocol(os.getenv("WORKSHOP_TOOL_CALL_STYLE", "tag"))


class NotReady(Exception):
    """The deployment or the activity is not set up for this action.
    `reason` lets the SPA say why in the student's language (X26)."""

    def __init__(self, message: str, reason: str = ""):
        super().__init__(message)
        self.reason = reason


class RateLimited(Exception):
    """Too many requests: LAMB's facade checks no quota and Ollama records no
    usage, so the tool limits each student itself (plan §8). `reason` tells
    the SPA which limit, so it can say it in the student's language."""

    def __init__(self, message: str, reason: str):
        super().__init__(message)
        self.reason = reason


def _limit(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return default


# What each kind of request may do per student, and how its use is counted:
# chat messages are turns (stored when they start, so a turn in progress
# counts); feedback runs and step-3 probes are counted from what they store.
# Feedback is one full non-streamed model call, a probe one embedding (X7).
_RATES = {
    "chat": (store.turns_since, (
        (timedelta(minutes=1), "WORKSHOP_MESSAGES_PER_MINUTE", 6, "minute",
         "You are sending messages very fast. Wait a minute and try again."),
        (timedelta(days=1), "WORKSHOP_MESSAGES_PER_DAY", 200, "day",
         "You have reached today's message limit for this activity."))),
    "feedback": (store.feedback_since, (
        (timedelta(minutes=10), "WORKSHOP_FEEDBACK_PER_10_MINUTES", 3, "feedback",
         "You have asked for feedback several times in a few minutes. Wait a few minutes and try again."),
        (timedelta(days=1), "WORKSHOP_FEEDBACK_PER_DAY", 20, "day",
         "You have reached today's feedback limit for this activity."))),
    "probe": (store.probes_since, (
        (timedelta(minutes=1), "WORKSHOP_PROBES_PER_MINUTE", 10, "minute",
         "You are testing very fast. Wait a minute and try again."),
        (timedelta(days=1), "WORKSHOP_PROBES_PER_DAY", 200, "day",
         "You have reached today's limit of test questions for this activity."))),
}


def check_rate(uid: int, rlid: str, guid: str, kind: str = "chat") -> None:
    count, windows = _RATES[kind]
    now = datetime.now(timezone.utc)
    for window, env, default, reason, message in windows:
        limit = _limit(env, default)
        since = (now - window).isoformat(timespec="seconds")
        if limit > 0 and count(uid, rlid, guid, since) >= limit:
            raise RateLimited(message, reason)


# Feedback and probes are stored only when they finish, so a student firing
# several at once would pass check_rate with all of them: one at a time each.
_running: set = set()


@contextlib.contextmanager
def one_at_a_time(kind: str, scope: tuple):
    key = (kind, *scope)
    if key in _running:
        raise RateLimited("Wait for the previous one to finish.", "running")
    _running.add(key)
    try:
        yield
    finally:
        _running.discard(key)


class ModelSlots:
    """At most WORKSHOP_MAX_MODEL_CALLS requests at the model at once (X5).

    One Ollama answers a few requests at a time, and LAMB's timeout (120 s)
    runs from when a request reaches it, so requests that queue inside
    Ollama time out. They queue here instead, where the wait does not count,
    and the student is told. Set it to the model server's parallelism
    (OLLAMA_NUM_PARALLEL); 0 means no limit."""

    def __init__(self):
        self._semaphore = None
        self._for = None
        self.waiting = 0

    def semaphore(self) -> asyncio.Semaphore | None:
        limit = _limit("WORKSHOP_MAX_MODEL_CALLS", 4)
        if limit <= 0:
            return None
        key = (asyncio.get_running_loop(), limit)
        if self._for != key:  # a new event loop (tests), or a new limit
            self._semaphore, self._for = asyncio.Semaphore(limit), key
        return self._semaphore


slots = ModelSlots()


@contextlib.asynccontextmanager
async def model_slot():
    semaphore = slots.semaphore()
    if semaphore is None:
        yield
        return
    async with semaphore:
        yield


def has_consented(session) -> bool:
    row = store.get_consent(*scope(session))
    return row is not None and row["accepted"] == 1 and row["version"] == CONSENT_VERSION


def scope(session) -> tuple[int, str, str]:
    return session["user_id"], session["resource_link_id"], session["consumer_guid"]


def engine_model() -> str:
    model = settings_store.get("engine_model")
    if not model:
        raise NotReady("The workshop engine is not configured: set it on the tool's /admin page.",
                       "engine_missing")
    return model


# Step 5's experiment (T18): the student lets the model read fewer tokens,
# so the budget's cuts (T14) happen to their own material.
INPUT_CAPS = (8000, 4000, 2000)


def budget(input_cap: int | None = None) -> Budget:
    value = settings_store.get("engine_context_tokens")
    b = Budget(context_tokens=int(value) if value else DEFAULT_CONTEXT_TOKENS)
    # Only a listed cap, and only below the real limit: the trace then never
    # claims a cap that changed nothing (T18).
    if input_cap in INPUT_CAPS and input_cap < b.input_limit:
        b.input_cap = input_cap
    return b


def input_caps() -> list[int]:
    """The caps step 5 offers: those that lower this deployment's limit."""
    limit = budget().input_limit
    return [c for c in INPUT_CAPS if c < limit]


def overflow_hint(e: ContextOverflow) -> str:
    """Point at the step-5 cap when that is the limit the request ran into."""
    if e.limit < budget().input_limit:
        return "You chose to let the model read less in step 5: choose a higher limit there."
    return ""


def counter() -> TokenCounter:
    """The token estimate for the engine model, as calibrated on /admin (X19);
    without a calibration, the qwen3.5:9b one (tokens.py)."""
    factor = settings_store.get("engine_token_factor")
    digits = settings_store.get("engine_token_split_digits")
    kwargs = {}
    if factor:
        kwargs["factor"] = float(factor)
    if digits in ("0", "1"):
        kwargs["split_digits"] = digits == "1"
    return TokenCounter(**kwargs)


# Excerpts placed in the prompt per search (step 3 and kb_search).
RETRIEVAL_K = 3

# Step 3's knowledge base is the student's own step-2 document, split and
# embedded in the tool's kb-server (plan T15). kb_status says where it is:
#   unavailable  no kb-server configured for this deployment
#   none         no document attached, so nothing to search
#   processing   being split and embedded (the kb-server ingests in the background)
#   ready        searchable
#   failed       could not be split or embedded
#   unreachable  the kb-server does not answer
_FILE_STATUS = {"completed": "ready", "failed": "failed", "cancelled": "failed", "deleted": "failed"}


def _kb(uid: int, rlid: str, guid: str) -> tuple[dict, int | None]:
    """(what kb_status reports, the collection id when it is ready)."""
    if not kb_client.configured():
        return {"status": "unavailable"}, None
    row = store.get_assistant(uid, rlid, guid)
    if row is None or row["document_text"] is None:
        return {"status": "none"}, None
    collection = store.student_collection(uid, rlid, guid)
    if collection is None:
        return {"status": "failed"}, None
    try:
        files = kb_client.list_files(collection["collection_id"])
    except kb_client.KbError:
        return {"status": "unreachable"}, None
    if not files:
        return {"status": "failed"}, None
    status = _FILE_STATUS.get(files[0].get("status"), "processing")
    chunks = files[0].get("document_count") or 0
    if status == "ready" and not chunks:
        status = "failed"
    view = {"status": status, "chunks": chunks, "chunk_size": collection["chunk_size"],
            "chunk_overlap": collection["chunk_overlap"]}
    return view, collection["collection_id"] if status == "ready" else None


def kb_status(uid: int, rlid: str, guid: str) -> dict:
    return _kb(uid, rlid, guid)[0]


def retriever(uid: int, rlid: str, guid: str):
    """The student's document as a knowledge base once it is searchable, or None."""
    collection_id = _kb(uid, rlid, guid)[1]
    return kb_client.KbServerRetriever(collection_id) if collection_id is not None else None


def index_document(uid: int, rlid: str, guid: str, name: str, text: str) -> None:
    """Make the step-2 document searchable for step 3 (T15): its extracted
    text, the same the context gets, in a fresh collection; the previous
    document's goes to kb_trash. A failure is only logged: kb_status reports
    it, and the document still works whole."""
    retention.drop_student_kb(uid, rlid, guid)
    if not kb_client.configured():
        return
    try:
        collection_id = kb_client.create_collection(
            kb_client.student_collection_name(guid, rlid, uid), f"taller-ia:{guid}:{rlid}:{uid}")
        info = kb_client.get_collection(collection_id) or {}
        store.add_student_collection(uid, rlid, guid, collection_id,
                                     info.get("embeddings_model") or {},
                                     kb_client.CHUNK_SIZE, kb_client.CHUNK_OVERLAP)
        kb_client.ingest_text(collection_id, name, text)
    except kb_client.KbError as e:
        logger.warning("document of user %s not indexed: %s (%s)", uid, e, e.detail[:300])


def enabled_tools(row, has_kb: bool) -> list:
    names = json.loads(row["tools"] or "[]") if row is not None else []
    specs = []
    if "calculator" in names:
        specs.append(tools.CALCULATOR)
    if "kb_search" in names and has_kb:
        specs.append(tools.KB_SEARCH)
    return specs


def run_tool(name: str, argument: str, kb=None) -> tuple[bool, str]:
    if name == "calculator":
        return tools.calculator(argument)
    if name == "kb_search" and kb is not None:
        try:
            return tools.kb_search(kb, argument, RETRIEVAL_K)
        except kb_client.KbError as e:
            return False, str(e)
    return False, f"there is no tool called {name!r}"


def config_from(row, has_kb: bool = False, whole_document: bool = True) -> AssistantConfig:
    if row is None:
        return AssistantConfig()
    doc = None
    if row["document_text"] is not None and whole_document:
        doc = Document(row["document_name"] or "document", row["document_text"])
    return AssistantConfig(instructions=row["instructions"], document=doc,
                           tools_text=protocol.describe(enabled_tools(row, has_kb)))


def _design(row, kb, rag_mode: str):
    """(config, rag_mode, the retriever kb_search may use) for one request.

    Connected in step 3 and switched on (D3), the document is searched instead
    of sent whole (T15). Switched off, the whole document goes and kb_search
    is withdrawn too, so the two runs differ in that one thing. Not connected,
    the document goes whole and the step-4 kb_search tool still works."""
    connected = kb is not None and row is not None and bool(row["retrieval_enabled"])
    mode = rag_mode if connected else "off"
    tool_kb = None if connected and mode == "off" else kb
    return config_from(row, tool_kb is not None, whole_document=mode == "off"), mode, tool_kb


_NOT_SEARCHABLE = {
    "none": "Attach a document in step 2 first: this step searches it.",
    "processing": "Your document is still being prepared for searching. Try again in a moment.",
    "failed": "Your document could not be prepared for searching. Remove it in step 2 and attach it again.",
    "unavailable": "This workshop has no knowledge base server.",
    "unreachable": "The knowledge base server cannot be reached right now.",
}


def probe(session, query_text: str) -> dict:
    """Step 3: what a test question retrieves from the student's document,
    every candidate included, without calling the model. Saved as a trace."""
    uid, rlid, guid = scope(session)
    check_rate(uid, rlid, guid, "probe")
    kb = retriever(uid, rlid, guid)
    if kb is None:
        status = kb_status(uid, rlid, guid)["status"]
        raise NotReady(_NOT_SEARCHABLE.get(status, "Your document cannot be searched."), f"kb_{status}")
    with one_at_a_time("probe", (uid, rlid, guid)):
        chunks = kb.search(query_text, RETRIEVAL_K)
    result = {**kb.last, "results": [
        {"rank": c.rank, "similarity": c.score, "data": c.text, "source": c.source,
         "selected": c.selected, "meta": c.meta} for c in chunks]}
    traces.save(uid, rlid, guid, "probe", result)
    return result


def assistant_view(row) -> dict:
    """The student's assistant as the wizard reads it."""
    if row is None:
        return {"instructions": "", "document": None, "retrieval_enabled": False,
                "tools": [], "current_step": 1}
    doc = None
    if row["document_text"] is not None:
        b, c = budget(), counter()
        tokens = c.count(row["document_text"])
        doc = {"name": row["document_name"], "bytes": row["document_bytes"],
               "chars": len(row["document_text"]), "tokens": tokens,
               "input_limit": b.input_limit, "tokenizer": c.name}
    return {"instructions": row["instructions"], "document": doc,
            "retrieval_enabled": bool(row["retrieval_enabled"]),
            "tools": json.loads(row["tools"] or "[]"), "current_step": row["current_step"]}


def turn_view(t) -> dict:
    return {"id": t["id"], "user": t["user_content"], "assistant": t["assistant_content"],
            "status": t["status"], "error": t["error"], "rag_mode": t["rag_mode"],
            "model": t["model"], "trace_id": t["trace_id"], "created_at": t["created_at"],
            "retrieved": t["retrieved"] if "retrieved" in t.keys() else 0,
            "tokens": t["tokens"] if "tokens" in t.keys() else None,
            "tool_calls": t["tool_calls"] if "tool_calls" in t.keys() else 0,
            "finish_reason": t["finish_reason"] if "finish_reason" in t.keys() else None,
            "conversation": t["conversation"]}


def preview(session, user_input: str, rag_mode: str = "off",
            input_cap: int | None = None) -> dict:
    """The request the next message would make, without calling LAMB, so
    steps 1-4 can show what the assistant receives as it is being built."""
    uid, rlid, guid = scope(session)
    # With the knowledge base on, the excerpts depend on the message sent, so
    # the preview has none.
    config, rag_mode, _ = _design(store.get_assistant(uid, rlid, guid),
                                  retriever(uid, rlid, guid), rag_mode)
    messages, trace = build(config, store.history(uid, rlid, guid), user_input,
                            budget=budget(input_cap), counter=counter())
    model = settings_store.get("engine_model") or "(engine not configured)"
    trace.payload = lamb_client.make_payload(model, messages, stream=True)
    return frames.observability(trace, phase="preview", rag_mode=rag_mode)


class _Turn:
    """Everything one chat turn needs to assemble each of its requests."""

    def __init__(self, session, message: str, rag_mode: str, input_cap: int | None = None):
        uid, rlid, guid = scope(session)
        self.scope = (uid, rlid, guid)
        self.model = engine_model()
        # The A/B switch (D3) only means something with the document
        # connected in step 3; self.kb is what kb_search may use.
        self.config, self.rag_mode, self.kb = _design(store.get_assistant(uid, rlid, guid),
                                                      retriever(uid, rlid, guid), rag_mode)
        self.tools_on = bool(self.config.tools_text)
        self.history = store.history(uid, rlid, guid)
        self.message = message
        self.retrieved, self.retrieval = [], None
        if self.rag_mode == "on":
            try:
                self.retrieved = self.kb.search(message, RETRIEVAL_K)
            except kb_client.KbError as e:
                raise NotReady(f"Your document's knowledge base is not available: {e}", "kb_down") from e
            self.retrieval = self.kb.last
        self.rounds: list[ToolRound] = []
        self.budget, self.counter = budget(input_cap), counter()

    def request(self):
        messages, trace = build(self.config, self.history, self.message,
                                retrieved=self.retrieved, tool_rounds=self.rounds,
                                budget=self.budget, counter=self.counter)
        if self.retrieval:
            trace.retrieval = {**self.retrieval, **(trace.retrieval or {})}
        trace.payload = lamb_client.make_payload(self.model, messages, stream=True)
        return trace


def start_chat(session, message: str, rag_mode: str, input_cap: int | None = None):
    """Validate and assemble the first request; return the SSE stream (an
    async generator).

    Blocking (the knowledge base search, the database): the route runs it in
    a thread (X4). Raises NotReady, RateLimited or ContextOverflow before
    anything is streamed, so the route can answer with a plain HTTP error."""
    check_rate(*scope(session))
    turn = _Turn(session, message, rag_mode, input_cap)
    trace = turn.request()
    turn_id = store.start_turn(*turn.scope, message, turn.rag_mode)
    return _chat_stream(turn, turn_id, trace)


def _content(text: str) -> str:
    return frames.sse({"choices": [{"index": 0, "delta": {"content": text}}]})


def _marker_prefix(text: str) -> int:
    """Length of the longest end of `text` that could begin CALL_MARKER."""
    for n in range(min(len(CALL_MARKER) - 1, len(text)), 0, -1):
        if CALL_MARKER.startswith(text[-n:]):
            return n
    return 0


def _split_held(held: str) -> tuple[str, str]:
    """(what can be shown now, what to keep holding back). Text is held from
    the first "<tool" that is or may still become a call; a "<tool" that
    cannot ("<toolbar>") is shown like any text (X16), and so is everything
    but an end that may be the start of the marker."""
    pos = 0
    while (at := held.find(CALL_MARKER, pos)) >= 0:
        if may_become_call(held[at:]):
            return held[:at], held[at:]
        pos = at + 1
    cut = len(held) - _marker_prefix(held)
    return held[:cut], held[cut:]


class _Reply:
    """What _relay read: the model's reply, and the call it ended with."""
    text = ""
    call = None


async def _relay(trace, tools_on: bool, shown: list[str], out: _Reply):
    """Forward one LAMB answer to the student, as SSE frames; leave the
    reply and the call in `out`.

    With tools on, text that may be the start of a call is held back. Once a
    complete call is read the stream is closed (the model was told to stop
    there) and the reply is cut right after the call. An unfinished call is
    shown as text: the format was not followed (`malformed`)."""
    reply, held = "", ""
    async with contextlib.aclosing(lamb_client.stream(trace.payload)) as stream:
        async for delta in stream:
            trace.model = delta.model or trace.model
            if delta.finish_reason:
                trace.finish_reason = delta.finish_reason
            if not delta.content:
                continue
            reply += delta.content
            if not tools_on:
                shown.append(delta.content)
                yield _content(delta.content)
                continue
            held += delta.content
            show, held = _split_held(held)
            if show:
                shown.append(show)
                yield _content(show)
            if held.startswith(CALL_MARKER):
                call = protocol.find_call(held)
                if call is not None:
                    out.text, out.call = reply[:len(reply) - len(held)] + held[:call.end], call
                    return
    if held and (call := protocol.find_call(held, at_end=True)) is not None:
        out.text, out.call = reply[:len(reply) - len(held)] + held[:call.end], call
        return
    if held:
        shown.append(held)
        yield _content(held)
        if CALL_START.search(held):
            yield frames.sse({"type": "tool_event", "data": {"type": "tool_malformed"}})
    out.text, out.call = reply, None


async def _at_the_model(trace, tools_on: bool, shown: list[str], out: _Reply):
    """_relay, once a model slot is free (X5). While the student waits for
    one, a `queue` frame says how many requests are ahead."""
    semaphore = slots.semaphore()
    acquired = False
    try:
        if semaphore is not None:
            if semaphore.locked():
                yield frames.sse({"type": "queue", "data": {"ahead": slots.waiting + 1}})
                slots.waiting += 1
                try:
                    await semaphore.acquire()
                finally:
                    slots.waiting -= 1
            else:
                await semaphore.acquire()
            acquired = True
        async with contextlib.aclosing(_relay(trace, tools_on, shown, out)) as relayed:
            async for frame in relayed:
                yield frame
    finally:
        if acquired:
            semaphore.release()


async def _chat_stream(turn: _Turn, turn_id: int, trace):
    uid, rlid, guid = turn.scope
    shown: list[str] = []
    finished = False
    rounds_log = []
    try:
        for round_no in range(MAX_TOOL_ROUNDS + 1):
            if round_no:
                # Assembly counts tokens, which takes a while for a long document.
                trace = await anyio.to_thread.run_sync(turn.request)
                if shown and not shown[-1].endswith("\n"):
                    # Keep the text before the call apart from what follows.
                    shown.append("\n\n")
                    yield _content("\n\n")
            frame = frames.observability(trace, "request", turn.rag_mode)
            frame["data"]["round"] = round_no
            yield frames.sse(frame)
            out = _Reply()
            # Calls are caught in the last round too: shown, a call is not an
            # answer (X15).
            async with contextlib.aclosing(_at_the_model(trace, turn.tools_on, shown, out)) as relayed:
                async for piece in relayed:
                    yield piece
            reply, call = out.text, out.call
            if call is None:
                break
            if round_no == MAX_TOOL_ROUNDS:
                yield frames.sse({"type": "tool_event", "data": {
                    "type": "tool_limit", "name": call.name, "args": call.arguments,
                    "round": round_no + 1, "limit": MAX_TOOL_ROUNDS}})
                raise LambError(
                    "tool_limit",
                    f"The model kept calling tools and did not answer within {MAX_TOOL_ROUNDS} tool calls.",
                    hint="Ask again more simply, or change the instructions or the tools.",
                    hint_code="simpler")
            yield frames.sse({"type": "tool_event", "data": {
                "type": "tool", "name": call.name, "args": call.arguments, "round": round_no + 1}})
            # kb_search asks the kb-server: not on the event loop (X4).
            ok, result = await anyio.to_thread.run_sync(run_tool, call.name, call.arguments, turn.kb)
            yield frames.sse({"type": "tool_event", "data": {
                "type": "tool_done", "name": call.name, "success": ok, "result": result,
                "round": round_no + 1}})
            turn.rounds.append(ToolRound(reply, protocol.format_result(call, result, ok)))
            rounds_log.append({"name": call.name, "args": call.arguments, "ok": ok,
                               "result": result, "call_text": reply})
        if not reply.strip():
            # An empty reply would be stored as an answer and then dropped from
            # the next request, which would carry two user messages in a row (X14).
            raise LambError("empty_answer", "The model sent an empty answer.",
                            hint="Send the message again.", hint_code="send_again")
        answer = "".join(shown)
        data = {**trace.to_dict(), "tool_rounds": rounds_log}
        sent = [{"name": log["name"], "call": r.call, "result": r.result}
                for log, r in zip(rounds_log, turn.rounds)]
        # The database writes stay on the event loop: they take milliseconds,
        # and an await here could be cancelled between storing the answer and
        # marking the turn finished.
        store.finish_turn(turn_id, answer, trace.model, traces.save(uid, rlid, guid, "chat", data),
                          sent, last_reply=reply)
        finished = True
        yield frames.sse(frames.observability(trace, "result", turn.rag_mode))
        yield "data: [DONE]\n\n"
    except LambError as e:
        logger.warning("chat turn %s failed: %s (%s)", turn_id, e.kind, e.detail[:300])
        data = {**trace.to_dict(), "tool_rounds": rounds_log,
                "error": {**e.to_dict(), "detail": e.detail}}
        store.fail_turn(turn_id, e.kind, traces.save(uid, rlid, guid, "chat", data), "".join(shown))
        finished = True
        yield frames.sse(frames.error(e.message, e.kind, e.hint, e.hint_code,
                                      **({"limit": MAX_TOOL_ROUNDS} if e.kind == "tool_limit" else {})))
    except ContextOverflow as e:
        # A tool round made the request too long to send.
        store.fail_turn(turn_id, "context_overflow",
                        traces.save(uid, rlid, guid, "chat", {**trace.to_dict(), "tool_rounds": rounds_log}),
                        "".join(shown))
        finished = True
        yield frames.sse(frames.error(
            "The tool results made the request longer than the model can read.",
            "context_overflow",
            " ".join(filter(None, [f"About {e.needed} tokens; the limit is {e.limit}.",
                                   overflow_hint(e)])),
            "overflow", needed=e.needed, limit=e.limit, step5_cap=bool(overflow_hint(e))))
    finally:
        if not finished:
            # The student pressed Stop (the stream was cancelled or closed) or
            # the server failed mid-answer: keep the turn, out of the history.
            # No await here: the task may be cancelled.
            store.fail_turn(turn_id, "aborted",
                            traces.save(uid, rlid, guid, "chat",
                                        {**trace.to_dict(), "tool_rounds": rounds_log}),
                            "".join(shown))


# --- step 6 --------------------------------------------------------------------------

def activity_rubric(resource_link_id: str, consumer_guid: str) -> dict:
    """The teacher's rubric, or the default one when none was saved."""
    saved = store.get_settings(resource_link_id, consumer_guid)["rubric"]
    return evaluation.validate_rubric(saved or evaluation.DEFAULT_RUBRIC)


async def formative_feedback(session) -> dict:
    """Run the rubric on the student's work and store the result (never in
    the gradebook). Returns what FormativeFeedback.svelte renders.

    The model call is awaited, so it holds no thread for its up to three
    minutes (X5), and it takes a model slot like a chat turn. One at a time
    per student, and limited like chat messages (X7)."""
    uid, rlid, guid = scope(session)
    with one_at_a_time("feedback", (uid, rlid, guid)):
        await anyio.to_thread.run_sync(check_rate, uid, rlid, guid, "feedback")
        rubric = await anyio.to_thread.run_sync(activity_rubric, rlid, guid)
        prepared = await anyio.to_thread.run_sync(
            evaluation.prepare, uid, rlid, guid, rubric, engine_model(), budget().input_limit,
            counter())
        try:
            async with model_slot():
                completion = await lamb_client.acomplete(prepared["payload"])
        except LambError as e:
            completion = e
        result = evaluation.finish(prepared, completion)
        trace_id = await anyio.to_thread.run_sync(
            traces.save, uid, rlid, guid, "feedback", result.pop("trace"))
        content = {"configured": True, **{k: v for k, v in result.items() if k != "model"}}
        await anyio.to_thread.run_sync(store.add_feedback, uid, rlid, guid, rubric, content,
                                       result.get("model"), trace_id)
    return {**content, "model": result.get("model"), "trace_id": trace_id}
