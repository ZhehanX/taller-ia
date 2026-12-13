"""Deleting what the workshop keeps about a student, and keeping tokens out
of logs and referrers: X8, X10, X13 (decision T24)."""

import json
import logging
from datetime import datetime, timedelta, timezone

import pytest

from app import db, main, sessions
from app.workshop import retention, service, store
from app.workshop.assembler import LABELS, segment_texts, trace_messages
from app.workshop.ports import Chunk
from conftest import frames_of, launch  # noqa: E402

SECRET = "SECRET-DNI-12345678Z"
DOCUMENT = f"# Fitxa\n\nNom: Alumna Prova. Document: {SECRET}. Viu a Girona."


class SecretRetriever:
    """Every excerpt carries the secret, as a real one of that document would."""

    def __init__(self):
        self.last = {}

    def search(self, query, k):
        self.last = {"query": query, "k": k, "candidate_count": 2}
        return [Chunk(f"Document: {SECRET}.", 0.9, "fitxa.md", 1, True, {}),
                Chunk("Viu a Girona.", 0.5, "fitxa.md", 2, k >= 2, {})]


def everything_stored(scope) -> str:
    """Every stored text of the student, as one string to search."""
    with db.get_conn() as conn:
        parts = [r[0] for r in conn.execute(
            "SELECT data FROM traces WHERE user_id = ? AND resource_link_id = ? AND consumer_guid = ?", scope)]
        parts += [r[0] or "" for r in conn.execute(
            "SELECT tool_rounds FROM turns WHERE user_id = ? AND resource_link_id = ? AND consumer_guid = ?", scope)]
    return "\n".join(parts)


@pytest.fixture
def student_with_a_document(client, lamb, monkeypatch):
    """A student who used the document every way it can be used: whole,
    searched, through kb_search, in a step-3 probe and in a feedback run."""
    kb = SecretRetriever()
    monkeypatch.setattr(service, "retriever", lambda uid, rlid, guid: kb)
    headers, uid = launch()
    client.put("/workshop/api/assistant", headers=headers, json={"tools": ["kb_search"]})
    client.post("/workshop/api/document", headers=headers,
                files={"file": ("fitxa.md", DOCUMENT.encode(), "text/markdown")})
    lamb["replies"] += [["D'acord."]]
    client.post("/workshop/api/chat", headers=headers, json={"message": "Llegeix-lo", "rag_mode": "off"})
    client.put("/workshop/api/assistant", headers=headers, json={"retrieval_enabled": True})
    lamb["replies"] += [["Vist."], ['<tool name="kb_search">document</tool>'], ["Fet."]]
    client.post("/workshop/api/chat", headers=headers, json={"message": "Què diu?", "rag_mode": "on"})
    client.post("/workshop/api/chat", headers=headers, json={"message": "Busca-ho", "rag_mode": "on"})
    client.post("/workshop/api/probe", headers=headers, json={"query": "document"})
    client.put("/workshop/api/reflection", headers=headers, json={"answers": {"q1": "x"}, "submit": True})
    lamb["replies"] += [['{"criteria": [], "overall_feedback": "x"}']]
    client.post("/workshop/api/feedback", headers=headers)
    scope = (uid, "link-1", "lms.test")
    assert SECRET in everything_stored(scope), "the fixture stored the secret everywhere"
    return headers, scope


# --- X8: removing the document ------------------------------------------------------------

def test_removing_the_document_takes_it_out_of_every_stored_request(client, lamb, student_with_a_document):
    headers, scope = student_with_a_document
    client.delete("/workshop/api/document", headers=headers)
    assert SECRET not in everything_stored(scope)
    with db.get_conn() as conn:
        kinds = [r[0] for r in conn.execute("SELECT kind FROM traces WHERE user_id = ?", scope[:1])]
    assert "probe" not in kinds, "the step-3 tests only searched the document"

    # The receipts still work: marked, and their segments still tile each message.
    turns = client.get("/workshop/api/state", headers=headers).json()["turns"]
    assert [t["user"] for t in turns] == ["Llegeix-lo", "Què diu?", "Busca-ho"], "the conversation stays"
    for t in turns:
        trace = client.get(f"/workshop/api/traces/{t['trace_id']}", headers=headers).json()
        assert trace["redacted"]["what"] == "document"
        texts, messages = segment_texts(trace), trace_messages(trace)
        for i, m in enumerate(messages):
            assert "".join(x for s, x in zip(trace["segments"], texts) if s["message"] == i) == m["content"]
    first = client.get(f"/workshop/api/traces/{turns[0]['trace_id']}", headers=headers).json()
    assert LABELS["removed"] in first["payload"]["messages"][0]["content"]

    # Later requests resend the kb_search round with the note, not the excerpts.
    lamb["replies"] += [["Ja no hi és."]]
    client.post("/workshop/api/chat", headers=headers, json={"message": "I ara?"})
    contents = [m["content"] for m in lamb["requests"][-1]["messages"]]
    assert not any(SECRET in c for c in contents)
    assert LABELS["result_removed"].format(name="kb_search") in contents


def test_replacing_the_document_takes_the_old_one_out(client, lamb, student_with_a_document):
    headers, scope = student_with_a_document
    client.post("/workshop/api/document", headers=headers,
                files={"file": ("altre.md", b"Un altre text.", "text/markdown")})
    assert SECRET not in everything_stored(scope)


# --- X8: one student, by the teacher or by themselves ---------------------------------------

def test_a_teacher_deletes_one_student(client, lamb):
    teacher, _ = launch("Teacher", "t1", instructor=True)
    a, uid_a = launch("Alumna", "u1")
    b, uid_b = launch("Alumne", "u2")
    for h in (a, b):
        lamb["replies"].append(["Hola."])
        client.post("/workshop/api/chat", headers=h, json={"message": "Hola"})
    db.set_grade(uid_a, "link-1", "lms.test", 0.8, "Bé")

    assert client.post(f"/dashboard/student/{uid_a}/delete",
                       headers={"Cookie": f"tool_session={teacher['X-Session-Token']}"}).status_code == 401
    assert client.post(f"/dashboard/student/{uid_a}/delete", headers=a).status_code == 403
    assert client.post(f"/dashboard/student/{uid_a}/delete", headers=teacher).json() == {"deleted": True}

    assert [p["user_id"] for p in db.participants("link-1", "lms.test")] == [uid_b]
    with db.get_conn() as conn:
        for table in ("turns", "traces", "grades", "enrollments", "sessions", "consent", "consent_log"):
            assert conn.execute(f"SELECT COUNT(*) FROM {table} WHERE user_id = ?", (uid_a,)).fetchone()[0] == 0
    assert client.get("/workshop/api/state", headers=a).status_code == 401, "logged out"
    assert client.get("/workshop/api/state", headers=b).json()["turns"], "the other student is untouched"
    assert client.post(f"/dashboard/student/{uid_a}/delete", headers=teacher).status_code == 404


def test_a_student_deletes_their_own_work(client, lamb):
    headers, uid = launch()
    lamb["replies"].append(["Hola."])
    client.post("/workshop/api/chat", headers=headers, json={"message": "Hola"})
    client.put("/workshop/api/assistant", headers=headers, json={"instructions": "x"})
    assert client.post("/workshop/api/me/delete", headers=headers).json() == {"deleted": True}
    state = client.get("/workshop/api/state", headers=headers).json()
    assert state["turns"] == [] and state["assistant"]["instructions"] == ""
    assert state["consent"]["accepted"] is False, "the notice is asked again"
    assert state["consent"]["has_work"] is False
    assert [p["user_id"] for p in db.participants("link-1", "lms.test")] == [uid], "still enrolled"


def test_work_from_an_earlier_notice_can_be_deleted_without_accepting(client, lamb):
    headers, uid = launch(consent=False)
    store.save_assistant(uid, "link-1", "lms.test", instructions="d'abans")
    assert client.get("/workshop/api/state", headers=headers).json()["consent"]["has_work"] is True
    assert client.post("/workshop/api/me/delete", headers=headers).status_code == 200
    assert store.get_assistant(uid, "link-1", "lms.test") is None


# --- X13: sessions, people, enrollments, the consent history ----------------------------------

def test_expired_sessions_go_a_day_later():
    uid = db.upsert_user("u1", "g", "u1", "A", "")
    old, recent = (sessions.create_session(uid, "l", "g", False) for _ in range(2))
    with db.get_conn() as conn:
        conn.execute("UPDATE sessions SET expires_at = ? WHERE token = ?",
                     ((datetime.now(timezone.utc) - timedelta(days=2)).isoformat(timespec="seconds"), old))
    assert retention.expire_sessions() == 1
    with db.get_conn() as conn:
        assert [r[0] for r in conn.execute("SELECT token FROM sessions")] == [recent]


def test_people_nothing_refers_to_are_forgotten():
    later = datetime.now(timezone.utc) + timedelta(hours=2)
    lone = db.upsert_user("lone", "g", "lone", "Ningú", "ningu@example.org")
    enrolled = db.upsert_user("e", "g", "e", "Alumna", "")
    db.upsert_enrollment(enrolled, "l", "g", "", "")
    creator = db.upsert_user("t", "g", "t", "Teacher", "")
    db.save_activity("l", "g", "c", "C", "T", "m", "", False, 3, creator)
    assert retention.forget_people() == 0, "not in the first hour: a launch is under way"
    assert retention.forget_people(now=later) == 1
    with db.get_conn() as conn:
        assert sorted(r[0] for r in conn.execute("SELECT id FROM users")) == sorted([enrolled, creator])


def test_consent_keeps_its_history():
    uid = db.upsert_user("u1", "g", "u1", "A", "")
    store.save_consent(uid, "l", "g", "v1")
    store.save_consent(uid, "l", "g", "v2")
    with db.get_conn() as conn:
        assert [r[0] for r in conn.execute("SELECT version FROM consent_log ORDER BY id")] == ["v1", "v2"]
    assert store.get_consent(uid, "l", "g")["version"] == "v2"


def test_the_sweep_also_ends_old_enrollments_and_grades(monkeypatch):
    monkeypatch.setenv("WORKSHOP_RETENTION_DAYS", "30")
    uid = db.upsert_user("u1", "lms.test", "u1", "A", "a@example.org")
    db.upsert_enrollment(uid, "link-1", "lms.test", "sid", "http://lms/outcomes")
    db.set_grade(uid, "link-1", "lms.test", 0.7, "Comentari del professor")
    store.save_assistant(uid, "link-1", "lms.test", instructions="x")
    long_ago = (datetime.now(timezone.utc) - timedelta(days=40)).isoformat(timespec="seconds")
    with db.get_conn() as conn:
        conn.execute("UPDATE student_assistant SET updated_at = ?", (long_ago,))
        conn.execute("UPDATE enrollments SET last_launch_at = ?", (long_ago,))
        conn.execute("UPDATE users SET created_at = ?", (long_ago,))
    assert retention.sweep() == {"enabled": True, "days": 30, "students": 1, "enrollments": 1}
    assert retention.forget_people() == 1
    with db.get_conn() as conn:
        for table in ("grades", "enrollments", "users"):
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0, table


def test_migration_7_keeps_the_consents_given_so_far(tmp_path):
    import sqlite3
    conn = sqlite3.connect(tmp_path / "old.db")
    conn.row_factory = sqlite3.Row
    conn.executescript(db._SCHEMA)
    db.migrate(conn, {v: sql for v, sql in db._MIGRATIONS.items() if v < 7})
    conn.executescript("""
        INSERT INTO users (id, lti_user_id, consumer_guid, created_at) VALUES (1, 's', 'g', 'x');
        INSERT INTO consent VALUES (1, 'link', 'g', 'v0', 1, '2026-10-30T10:00:00+00:00');""")
    db.migrate(conn)
    assert [tuple(r) for r in conn.execute("SELECT user_id, version, action, at FROM consent_log")] == [
        (1, "v0", "accepted", "2026-10-30T10:00:00+00:00")]


# --- X10: tokens in logs and referrers --------------------------------------------------------

def test_the_access_log_hides_session_tokens():
    record = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
                               ("127.0.0.1:5000", "GET", "/workshop/?session=abc123SECRET&lang=ca", "1.1", 200),
                               None)
    assert main.HideSessionTokens().filter(record)
    line = record.getMessage()
    assert "abc123SECRET" not in line and "session=[hidden]&lang=ca" in line
    assert any(isinstance(f, main.HideSessionTokens) for f in logging.getLogger("uvicorn.access").filters)


def test_no_page_sends_its_url_as_a_referrer(client):
    assert client.get("/healthz").headers["referrer-policy"] == "no-referrer"
    headers, _ = launch()
    assert client.get("/workshop/api/state", headers=headers).headers["referrer-policy"] == "no-referrer"
