"""/admin and the upload limits: X19, X30, X31, X32."""

import asyncio
import json

import pytest

from app import config, settings_store
from app.main import app
from app.routers import admin
from app.workshop import documents, service
from conftest import launch  # noqa: E402

GOOD = {"username": "unit", "password": "unit-password"}


@pytest.fixture(autouse=True)
def no_failures():
    admin._failures.clear()
    yield
    admin._failures.clear()


def login(client, **form):
    return client.post("/admin/login", data=form, follow_redirects=False)


def test_a_username_with_accents_is_just_wrong(client):
    """X30: hmac.compare_digest refused non-ASCII str: a 500."""
    assert login(client, username="ñandú", password="x").status_code == 401


def test_failed_logins_are_limited(client):
    """X31: thirty wrong passwords were thirty 401s."""
    for _ in range(admin.MAX_FAILURES):
        assert login(client, username="unit", password="wrong").status_code == 401
    assert login(client, username="unit", password="wrong").status_code == 429
    assert login(client, **GOOD).status_code == 429, "not even the right password, for a while"
    admin._failures.clear()
    assert login(client, **GOOD).status_code == 303


def test_the_admin_cookie_is_secure_over_https(client, monkeypatch):
    """X31: with SameSite=lax only, it went over plain HTTP too."""
    assert "secure" not in login(client, **GOOD).headers["set-cookie"].lower(), "http://tool.test"
    monkeypatch.setattr(config, "PUBLIC_BASE_URL", "https://tool.example")
    assert "secure" in login(client, **GOOD).headers["set-cookie"].lower()


def test_the_token_calibration_is_set_on_admin(client):
    """X19: a new pilot model needed a code change to count its tokens."""
    assert service.counter().factor == 1.15 and service.counter().split_digits
    client.cookies.set("admin_session", login(client, **GOOD).cookies["admin_session"])
    form = {"engine_token_factor": "1.4"}  # the digits box unticked
    assert client.post("/admin/settings", data=form, follow_redirects=False).status_code == 303
    counter = service.counter()
    assert (counter.factor, counter.split_digits) == (1.4, False)
    assert "o200k_base x 1.4" in counter.name and "digit" not in counter.name
    headers, _ = launch()
    assert client.get("/workshop/api/state", headers=headers).json()["budget"]["tokenizer"] == counter.name
    r = client.post("/admin/settings", data={"engine_token_factor": "nine"}, follow_redirects=False)
    assert r.status_code == 400 and settings_store.get("engine_token_factor") == "1.4"
    client.post("/admin/settings", data={"engine_token_factor": "1.15",
                                         "engine_token_split_digits": "on"}, follow_redirects=False)
    assert service.counter().split_digits is True


def upload_by_length(headers, length, body=b"x"):
    """POST /document announcing `length` bytes, through the ASGI app."""
    sent = []

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message):
        sent.append(message)
    hdrs = [(b"x-session-token", headers["X-Session-Token"].encode()),
            (b"content-type", b"multipart/form-data; boundary=x")]
    if length is not None:
        hdrs.append((b"content-length", str(length).encode()))
    asyncio.run(app({"type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"},
                     "http_version": "1.1", "method": "POST", "scheme": "http",
                     "path": "/workshop/api/document", "raw_path": b"/workshop/api/document",
                     "query_string": b"", "root_path": "", "headers": hdrs,
                     "client": ("127.0.0.1", 1), "server": ("testserver", 80)}, receive, send))
    return sent[0]["status"], json.loads(sent[1]["body"])


def test_an_upload_too_large_is_refused_before_it_is_read():
    """X32: FastAPI read the whole request before the route checked its size."""
    headers, _ = launch()
    status, body = upload_by_length(headers, 2 * 1024 ** 3)  # announces 2 GB, sends 1 byte
    assert (status, body["code"], body["mb"]) == (413, "too_large", 10)
    assert upload_by_length(headers, None)[0] == 411


def test_a_text_too_long_is_refused(client):
    """X32: 10 MB of text is some 12,000 excerpts to embed."""
    headers, _ = launch()
    text = "a" * (documents.MAX_TEXT_CHARS + 1)
    r = client.post("/workshop/api/document", headers=headers, files={"file": ("llarg.txt", text.encode())})
    assert (r.status_code, r.json()["code"], r.json()["chars"]) == (422, "too_long", documents.MAX_TEXT_CHARS)
    ok = client.post("/workshop/api/document", headers=headers,
                     files={"file": ("prou.txt", ("a" * documents.MAX_TEXT_CHARS).encode())})
    assert ok.status_code == 200
