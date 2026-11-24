"""A class at once: the event loop, the thread pool, Stop, the model queue
and the per-student limits (X4, X5, X6, X7).

These drive the ASGI app directly, the way uvicorn does (ASGI spec 2.3, so
Starlette watches for the client going away), with a fake LAMB that thinks
until it is told to answer."""

import asyncio
import json
import time

import anyio
import httpx
import pytest

from app import lamb_client, settings_store
from app.main import app
from app.workshop import documents, service, store
from conftest import ENGINE, launch  # noqa: E402

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")


def sse_line(content):
    return ("data: " + json.dumps({"model": "qwen3.5:9b",
                                   "choices": [{"index": 0, "delta": {"content": content}}]})
            + "\n\n").encode()


class SlowLamb:
    """LAMB that "thinks" until `release` is set, then streams `chunks`
    `gap` seconds apart. Counts what a real one would notice."""

    def __init__(self, chunks=("Hola",), gap=0.0):
        self.release = asyncio.Event()
        self.chunks, self.gap = chunks, gap
        self.started = self.cancelled = self.active = self.max_active = self.produced = 0

    async def handler(self, request):
        self.started += 1
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            await self.release.wait()
        except asyncio.CancelledError:
            self.cancelled += 1  # the tool closed the connection while the model thought
            self.active -= 1
            raise

        async def body():
            try:
                for c in self.chunks:
                    self.produced += 1
                    yield sse_line(c)
                    if self.gap:
                        await asyncio.sleep(self.gap)
                yield b"data: [DONE]\n\n"
            finally:
                self.active -= 1
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body())


@pytest.fixture
def engine(monkeypatch):
    settings_store.set_value("lamb_api_base", "http://lamb.test")
    settings_store.set_value("lamb_api_key", "lamb_ak_test")
    settings_store.set_value("engine_model", ENGINE)
    monkeypatch.setenv("WORKSHOP_MESSAGES_PER_MINUTE", "0")

    def use(fake):
        monkeypatch.setattr(lamb_client, "_TRANSPORT", httpx.MockTransport(fake.handler))
    return use


async def call(method, path, headers, body=None, gone=None, on_send=None):
    """One request through the ASGI app. `gone`: an event that, once set,
    makes the client disconnect. Returns the messages the app sent."""
    raw = json.dumps(body).encode() if body is not None else b""
    sent, delivered = [], False

    async def receive():
        nonlocal delivered
        if not delivered:
            delivered = True
            return {"type": "http.request", "body": raw, "more_body": False}
        await (gone or asyncio.Event()).wait()
        return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)
        if on_send:
            on_send(message)

    hdrs = {**headers, "content-type": "application/json"}
    await app({"type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"},
               "http_version": "1.1", "method": method, "scheme": "http", "path": path,
               "raw_path": path.encode(), "query_string": b"", "root_path": "",
               "headers": [(k.lower().encode(), v.encode()) for k, v in hdrs.items()],
               "client": ("127.0.0.1", 50000), "server": ("testserver", 80)}, receive, send)
    return sent


def body_of(sent):
    return b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body").decode()


def frames(sent):
    return [line[6:] if line[6:] == "[DONE]" else json.loads(line[6:])
            for line in body_of(sent).splitlines() if line.startswith("data: ")]


async def until(condition, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        await asyncio.sleep(0.01)


def turn_states(headers):
    from conftest import launch as _  # noqa: F401
    with store.get_conn() as conn:
        row = conn.execute("SELECT user_id, resource_link_id, consumer_guid FROM sessions "
                           "WHERE token = ?", (headers["X-Session-Token"],)).fetchone()
    return [(t["status"], t["error"]) for t in store.get_turns(*row)]


# --- X6: Stop ------------------------------------------------------------------------

def test_stop_while_the_model_thinks_closes_the_call_and_aborts_the_turn(engine):
    headers, _ = launch()

    async def main():
        lamb, gone = SlowLamb(), asyncio.Event()
        engine(lamb)
        task = asyncio.create_task(call("POST", "/workshop/api/chat", headers,
                                        {"message": "Hola"}, gone=gone))
        await until(lambda: lamb.started == 1)
        gone.set()  # the student pressed Stop: the browser drops the connection
        sent = await asyncio.wait_for(task, 5)
        return lamb, sent

    lamb, sent = asyncio.run(main())
    assert lamb.cancelled == 1, "the request to LAMB was closed, not left to finish"
    assert [f["data"]["phase"] for f in frames(sent)] == ["request"]
    assert turn_states(headers) == [("error", "aborted")]


def test_stop_mid_answer_stops_reading_it(engine):
    headers, _ = launch()

    async def main():
        lamb, gone = SlowLamb(chunks=[f"paraula{i} " for i in range(100)], gap=0.01), asyncio.Event()
        engine(lamb)
        lamb.release.set()
        seen = []

        def on_send(message):
            if b'"content"' in message.get("body", b""):
                seen.append(message)
                if len(seen) == 3:
                    gone.set()
        await asyncio.wait_for(call("POST", "/workshop/api/chat", headers, {"message": "Hola"},
                                    gone=gone, on_send=on_send), 5)
        produced = lamb.produced
        await asyncio.sleep(0.3)
        return lamb, produced

    lamb, produced = asyncio.run(main())
    assert produced < 20 and lamb.produced == produced, "nothing more was read after Stop"
    assert turn_states(headers) == [("error", "aborted")]


def test_a_stream_closed_at_a_frame_aborts_the_turn(engine):
    """The other way a stream ends early: closed while it waits at a frame."""
    headers, uid = launch()

    async def main():
        lamb = SlowLamb()
        engine(lamb)
        session = {"user_id": uid, "resource_link_id": "link-1", "consumer_guid": "lms.test"}
        stream = service.start_chat(session, "Hola", "off")
        first = await stream.__anext__()
        await stream.aclose()
        return first

    assert '"phase": "request"' in asyncio.run(main())
    assert turn_states(headers) == [("error", "aborted")]


# --- X5: waiting for the model holds no thread; the queue -----------------------------

def test_a_class_waiting_for_the_model_holds_no_threads(engine, monkeypatch):
    monkeypatch.setenv("WORKSHOP_MAX_MODEL_CALLS", "0")  # all at the model, as in the review
    students = [launch(f"S{i}", f"u{i}")[0] for i in range(45)]
    other, _ = launch("Other", "other")

    async def main():
        lamb = SlowLamb()
        engine(lamb)
        tasks = [asyncio.create_task(call("POST", "/workshop/api/chat", h, {"message": "Hola"}))
                 for h in students]
        await until(lambda: lamb.started == 45, timeout=20)
        busy = anyio.to_thread.current_default_thread_limiter().borrowed_tokens
        started = time.monotonic()
        state = await call("GET", "/workshop/api/state", other)
        took = time.monotonic() - started
        lamb.release.set()
        done = await asyncio.gather(*tasks)
        return busy, took, state, done

    busy, took, state, done = asyncio.run(main())
    assert busy == 0, "45 answers in progress, no thread held"
    assert state[0]["status"] == 200 and took < 2, took
    assert all(frames(s)[-1] == "[DONE]" for s in done)


def test_over_the_limit_requests_wait_in_the_tool_and_say_so(engine, monkeypatch):
    monkeypatch.setenv("WORKSHOP_MAX_MODEL_CALLS", "2")
    students = [launch(f"S{i}", f"u{i}")[0] for i in range(3)]

    async def main():
        lamb = SlowLamb()
        engine(lamb)
        tasks = []
        for h in students:
            tasks.append(asyncio.create_task(call("POST", "/workshop/api/chat", h, {"message": "Hola"})))
            await until(lambda: lamb.started + service.slots.waiting == len(tasks))
        assert (lamb.started, service.slots.waiting) == (2, 1)
        lamb.release.set()
        return lamb, await asyncio.gather(*tasks)

    lamb, done = asyncio.run(main())
    assert lamb.started == 3, "the third reached LAMB once a slot was free"
    queued = [f for f in frames(done[2]) if isinstance(f, dict) and f.get("type") == "queue"]
    assert queued == [{"type": "queue", "data": {"ahead": 1}}]
    assert all(frames(s)[-1] == "[DONE]" for s in done)


# --- X4: blocking work is off the event loop ----------------------------------------------

def slow(seconds, value=None):
    def f(*args, **kwargs):
        time.sleep(seconds)
        return value
    return f


@pytest.mark.parametrize("path, body", [
    ("/workshop/api/preview", {"message": "Hola"}),
    ("/workshop/api/probe", {"query": "vapor"}),
    ("/workshop/api/chat", {"message": "Hola"}),
])
def test_a_slow_kb_server_does_not_stop_everyone_else(engine, monkeypatch, path, body):
    """The kb-server answered in 3 s and every other request waited (review §6)."""
    headers, _ = launch()
    monkeypatch.setattr(service, "retriever", slow(1.0))

    async def main():
        lamb = SlowLamb()
        engine(lamb)
        started = time.monotonic()
        # The slow request gets the loop as soon as this one waits for anything.
        task = asyncio.create_task(call("POST", path, headers, body))
        health = await call("GET", "/healthz", {})
        took = time.monotonic() - started
        lamb.release.set()
        await task  # let its thread finish before the next test removes the database
        return health, took

    health, took = asyncio.run(main())
    assert health[0]["status"] == 200 and took < 0.5, took


def test_document_conversion_does_not_stop_everyone_else(monkeypatch):
    headers, _ = launch()
    monkeypatch.setattr(documents, "extract_text", slow(1.0, "text"))

    async def main():
        boundary = "x1x"
        payload = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"a.pdf\"\r\n"
                   f"Content-Type: application/pdf\r\n\r\n%PDF\r\n--{boundary}--\r\n").encode()
        sent, delivered = [], False

        async def receive():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": payload, "more_body": False}
            await asyncio.Event().wait()

        async def send(message):
            sent.append(message)
        scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"}, "http_version": "1.1",
                 "method": "POST", "scheme": "http", "path": "/workshop/api/document",
                 "raw_path": b"/workshop/api/document", "query_string": b"", "root_path": "",
                 "headers": [(b"x-session-token", headers["X-Session-Token"].encode()),
                             (b"content-type", f"multipart/form-data; boundary={boundary}".encode()),
                             (b"content-length", str(len(payload)).encode())],
                 "client": ("127.0.0.1", 1), "server": ("testserver", 80)}
        started = time.monotonic()
        task = asyncio.create_task(app(scope, receive, send))
        health = await call("GET", "/healthz", {})
        took = time.monotonic() - started
        await task
        return health, took, sent

    health, took, sent = asyncio.run(main())
    assert took < 0.5, took
    assert sent[0]["status"] == 200


# --- X7: feedback and probes are limited per student ----------------------------------

def test_feedback_is_rate_limited(client, lamb, monkeypatch):
    monkeypatch.setenv("WORKSHOP_FEEDBACK_PER_10_MINUTES", "3")
    headers, _ = launch()
    client.put("/workshop/api/reflection", headers=headers,
               json={"answers": {"q1": "x"}, "submit": True})
    lamb["replies"] += [['{"criteria": [], "overall_feedback": "x"}']] * 4
    for _ in range(3):
        assert client.post("/workshop/api/feedback", headers=headers).status_code == 200
    r = client.post("/workshop/api/feedback", headers=headers)
    assert (r.status_code, r.json()["code"], r.json()["reason"]) == (429, "rate_limited", "feedback")
    assert len(lamb["requests"]) == 3, "the fourth never reached LAMB"


def test_one_feedback_at_a_time():
    scope = (1, "link-1", "lms.test")
    with service.one_at_a_time("feedback", scope):
        with pytest.raises(service.RateLimited) as e:
            with service.one_at_a_time("feedback", scope):
                pass
        assert e.value.reason == "running"
        with service.one_at_a_time("feedback", (2, "link-1", "lms.test")):
            pass  # another student is not held up
    with service.one_at_a_time("feedback", scope):
        pass  # and it is free again afterwards


def test_probes_are_rate_limited(client, monkeypatch):
    from test_retrieval import FakeRetriever
    fake = FakeRetriever()
    monkeypatch.setattr(service, "retriever", lambda uid, rlid, guid: fake)
    monkeypatch.setenv("WORKSHOP_PROBES_PER_MINUTE", "2")
    headers, _ = launch()
    for _ in range(2):
        assert client.post("/workshop/api/probe", headers=headers, json={"query": "x"}).status_code == 200
    r = client.post("/workshop/api/probe", headers=headers, json={"query": "x"})
    assert (r.status_code, r.json()["reason"]) == (429, "minute")
    assert len(fake.queries) == 2, "the third was not searched"
