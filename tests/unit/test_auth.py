"""Who a request acts for (app/auth.py) and the template entry points that
are gone: X2, X3, X11, X36."""

import sqlite3

from app import db, sessions
from app.workshop import store
from conftest import launch  # noqa: E402
from test_workshop_api import _signed_launch  # noqa: E402


def cookie(headers):
    """The same session as the template's cookie, without the header."""
    return {"Cookie": f"tool_session={headers['X-Session-Token']}"}


def test_the_template_chat_is_gone(client):
    """X2: /chat/send skipped consent, the rate limit and the retention sweep."""
    student, _ = launch(consent=False)
    assert client.post("/chat/send", headers=student, json={"message": "Hola"}).status_code == 404
    assert client.get("/chat", headers=student).status_code == 404
    assert client.get("/waiting", headers=student).status_code == 200


def test_teacher_writes_need_the_header_not_the_cookie(client):
    """X3: a form on another site can make the browser send the cookie, never
    the header. With the cookie alone nothing is deleted, graded or sent."""
    teacher, _ = launch("Teacher", "t1", instructor=True)
    student, uid = launch()
    store.save_assistant(uid, "link-1", "lms.test", instructions="la meva feina")
    other_site = {**cookie(teacher), "Origin": "https://evil.example"}

    assert client.post("/dashboard/purge", headers=other_site).status_code == 401
    assert store.get_assistant(uid, "link-1", "lms.test") is not None
    r = client.post("/grades/set", headers={**other_site, "Content-Type": "text/plain"},
                    content=f'{{"user_id": {uid}, "score": 0.1}}')
    assert r.status_code == 401 and db.gradable_rows("link-1", "lms.test") == []
    assert client.post("/grades/send", headers=other_site).status_code == 401
    assert client.post("/setup", headers=other_site, data={"title": "x"}).status_code == 401

    # The tool's own pages send the header, and that still works.
    assert client.post("/dashboard/purge", headers=teacher).json() == {"students": 1}


def test_the_workshop_api_needs_the_header(client):
    student, uid = launch()
    r = client.put("/workshop/api/assistant", headers=cookie(student), json={"instructions": "x"})
    assert r.status_code == 401 and store.get_assistant(uid, "link-1", "lms.test") is None
    assert client.get("/workshop/api/state", headers=cookie(student)).status_code == 401
    assert client.get("/workshop/api/state", headers=student).status_code == 200


def test_a_query_token_is_not_enough_for_the_api(client):
    student, _ = launch()
    token = student["X-Session-Token"]
    assert client.get(f"/workshop/api/state?session={token}").status_code == 401


def test_teacher_first_holds_in_the_api_too(client):
    """X11: the launch sends a waiting student to /waiting; editing the URL
    to /workshop/ must not get them in."""
    teacher, _ = launch("Teacher", "t1", instructor=True)
    store.save_settings("link-1", "lms.test", teacher_first=True)
    student, _ = launch()
    for method, path, kwargs in (("get", "/workshop/api/state", {}),
                                 ("post", "/workshop/api/chat", {"json": {"message": "Hola"}})):
        r = getattr(client, method)(path, headers=student, **kwargs)
        assert (r.status_code, r.json()["code"]) == (403, "teacher_first"), path
    assert client.get("/workshop/api/state", headers=teacher).status_code == 200

    client.put("/workshop/api/reflection", headers=teacher, json={"answers": {"q1": "x"}, "submit": True})
    assert client.get("/workshop/api/state", headers=student).status_code == 200


def test_an_activity_not_set_up_is_closed_to_students(client):
    student, uid = launch()
    with db.get_conn() as conn:
        conn.execute("DELETE FROM activities")
    r = client.get("/workshop/api/state", headers=student)
    assert (r.status_code, r.json()["code"]) == (409, "not_configured")


def test_teacher_first_survives_a_cleanup_of_sessions(client):
    """Instructors are recorded apart from their sessions (migration 6)."""
    teacher, tid = launch("Teacher", "t1", instructor=True)
    client.put("/workshop/api/reflection", headers=teacher, json={"answers": {"q1": "x"}, "submit": True})
    with db.get_conn() as conn:
        conn.execute("DELETE FROM sessions")
    assert store.teacher_has_tried("link-1", "lms.test")


def test_migration_6_finds_the_instructors_in_the_sessions(tmp_path):
    conn = sqlite3.connect(tmp_path / "old.db")
    conn.row_factory = sqlite3.Row
    conn.executescript(db._SCHEMA)
    db.migrate(conn, {v: sql for v, sql in db._MIGRATIONS.items() if v < 6})
    conn.executescript("""
        INSERT INTO users (id, lti_user_id, consumer_guid, created_at) VALUES (1, 't', 'g', 'x'), (2, 's', 'g', 'x');
        INSERT INTO sessions VALUES ('a', 1, 'link', 'g', 1, '2026-01-02', '2026-01-03');
        INSERT INTO sessions VALUES ('b', 1, 'link', 'g', 1, '2026-01-01', '2026-01-02');
        INSERT INTO sessions VALUES ('c', 2, 'link', 'g', 0, '2026-01-01', '2026-01-02');""")
    assert db.migrate(conn) == max(db._MIGRATIONS)
    assert [tuple(r) for r in conn.execute("SELECT * FROM instructors")] == [(1, "link", "g", "2026-01-01")]


def test_a_launch_without_a_user_id_is_rejected(client):
    """X36: every such launch would share one user row and one student's work."""
    launch(lti_user="teacher", instructor=True)
    r = client.post("/lti/launch", data=_signed_launch("Learner", user_id=""), follow_redirects=False)
    assert r.status_code == 400 and "user_id" in r.text
    with db.get_conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM users WHERE lti_user_id = ''").fetchone()[0] == 0


def test_an_instructor_launch_records_the_instructor(client):
    launch(lti_user="teacher", instructor=True)
    client.post("/lti/launch", data=_signed_launch("Instructor", user_id="t2"), follow_redirects=False)
    with db.get_conn() as conn:
        rows = conn.execute("SELECT u.lti_user_id FROM instructors i JOIN users u ON u.id = i.user_id "
                            "ORDER BY u.lti_user_id").fetchall()
    assert [r[0] for r in rows] == ["t2", "teacher"]
