"""Data retention (plan Phase 7, the old branch's decision C9; T24).

Nothing is deleted automatically unless the deployment opts in with
WORKSHOP_RETENTION_DAYS (the old branch recommended 180). Then a sweep — once
at startup and once a day — removes:

- a student's workshop data (their assistant and document text, the
  conversation and its traces, reflection, feedback, consent and its
  history, and their document's collection in the tool's kb-server: vectors,
  stored file, records) once they have not used the activity for that many
  days;
- then, once they have not launched it for that long either, their
  enrollment and the grade row this tool keeps (the LMS has its own copy).

Every day, setting or not: sessions a day past their expiry go, and so do
users no row refers to any more, with their name and email (X13).

At any time a student can delete their own work (delete_own_work), and a
teacher one student's or every student's (delete_student, purge_activity).
Removing the document also takes its text out of the stored requests
(forget_document, X8).

A teacher can also delete all student data of an activity at any time from
the dashboard (purge_activity). Only students are deleted, the people
enrolled through a student launch: the teacher's own trial run stays, and
with it "teacher first". Grades and LTI enrollment rows belong to the
template's grade passback and are left alone.

A collection is deleted in the kb-server through kb_trash: if the kb-server
cannot be reached, it stays there and empty_kb_trash retries it at startup
and once a day, retention setting or not, since the deletion was already
decided."""

import json
import logging
import os
from datetime import datetime, timedelta, timezone

from ..db import get_conn, now_iso
from . import kb_client, store
from .assembler import LABELS, segment_texts, trace_messages, utf16_len

logger = logging.getLogger("workshop.retention")

RETENTION_DAYS_ENV = "WORKSHOP_RETENTION_DAYS"
# Deletion order matters: foreign keys are enforced (db.get_conn), and turns
# and feedback both reference traces(id), so they go first.
# `messages` holds what the template's removed /chat/send wrote (X2).
_STUDENT_TABLES = ("turns", "feedback", "traces", "reflections", "consent", "consent_log",
                   "student_assistant", "messages")
_SCOPE = "user_id = ? AND resource_link_id = ? AND consumer_guid = ?"


def retention_days() -> int | None:
    value = os.getenv(RETENTION_DAYS_ENV, "").strip()
    try:
        days = int(value)
    except ValueError:
        return None
    return days if days > 0 else None


def _delete_trashed(collection_id: int) -> bool:
    """Delete one kb_trash collection in the kb-server; False if that cannot
    be done now (it stays in kb_trash)."""
    if not kb_client.configured():
        return False
    try:
        kb_client.delete_collection(collection_id)  # False when already gone
    except kb_client.KbError as e:
        logger.warning("kb collection %s not deleted yet: %s", collection_id, e)
        return False
    store.forget_trashed(collection_id)
    return True


def drop_student_kb(user_id: int, resource_link_id: str, consumer_guid: str) -> bool:
    """Stop searching the student's document and delete its collection
    (now, or later through kb_trash). False if they had none."""
    collection_id = store.retire_student_collection(user_id, resource_link_id, consumer_guid)
    if collection_id is None:
        return False
    _delete_trashed(collection_id)
    return True


def empty_kb_trash() -> int:
    """Retry the deletions the kb-server has not confirmed; return how many
    went through."""
    return sum(_delete_trashed(cid) for cid in store.kb_trash())


def purge_student(user_id: int, resource_link_id: str, consumer_guid: str) -> None:
    drop_student_kb(user_id, resource_link_id, consumer_guid)
    with get_conn() as conn:
        for table in _STUDENT_TABLES:
            conn.execute(
                f"DELETE FROM {table} WHERE user_id = ? AND resource_link_id = ? AND consumer_guid = ?",
                (user_id, resource_link_id, consumer_guid))


def delete_own_work(user_id: int, resource_link_id: str, consumer_guid: str) -> None:
    """A student deletes their work in an activity (X8): everything
    purge_student removes, consent included, so the notice is shown again.
    The enrollment and the grade row are the teacher's record and stay."""
    purge_student(user_id, resource_link_id, consumer_guid)


def delete_student(user_id: int, resource_link_id: str, consumer_guid: str) -> None:
    """A teacher deletes one student of an activity, at the student's or a
    parent's request (X8): their work, their enrollment, the grade row this
    tool keeps, their sessions in the activity; then the person, if no other
    activity still refers to them."""
    purge_student(user_id, resource_link_id, consumer_guid)
    with get_conn() as conn:
        for table in ("grades", "enrollments", "sessions"):
            conn.execute(f"DELETE FROM {table} WHERE {_SCOPE}", (user_id, resource_link_id, consumer_guid))
    forget_people()


def forget_document(user_id: int, resource_link_id: str, consumer_guid: str) -> dict:
    """Take a removed or replaced document out of what is stored (X8): the
    step-3 test questions, which only searched it, are deleted; in the stored
    requests its text, its excerpts and kb_search results become a short
    note, and so do the kb_search results resent as history. The
    conversation itself (the student's messages and the answers) stays.

    A request changed this way is marked `redacted`: it no longer is the
    bytes that were sent, and the panel says so. The token counts stay
    those of what was sent."""
    scope = (user_id, resource_link_id, consumer_guid)
    removed_results = set()
    changed = 0
    with get_conn() as conn:
        probes = conn.execute(f"DELETE FROM traces WHERE {_SCOPE} AND kind = 'probe'", scope).rowcount
        for row in conn.execute(f"SELECT id, data FROM traces WHERE {_SCOPE} AND kind = 'chat'",
                                scope).fetchall():
            data = json.loads(row["data"])
            removed_results |= {r["result"] for r in data.get("tool_rounds") or []
                                if r.get("name") == "kb_search" and r.get("result")}
            if _redact(data):
                conn.execute("UPDATE traces SET data = ? WHERE id = ?",
                             (json.dumps(data, ensure_ascii=False), row["id"]))
                changed += 1
        for row in conn.execute(f"SELECT id, tool_rounds FROM turns WHERE {_SCOPE} AND tool_rounds IS NOT NULL",
                                scope).fetchall():
            rounds = json.loads(row["tool_rounds"])
            for r in rounds:
                if r.get("name") == "kb_search":
                    r["result"] = LABELS["result_removed"].format(name="kb_search")
            conn.execute("UPDATE turns SET tool_rounds = ? WHERE id = ?",
                         (json.dumps(rounds, ensure_ascii=False), row["id"]))
        # Feedback runs read the conversation, kb_search results included
        # (before T25 left them out of the transcript).
        for row in conn.execute(f"SELECT id, data FROM traces WHERE {_SCOPE} AND kind = 'feedback'",
                                scope).fetchall():
            text = row["data"]
            for result in removed_results:
                text = text.replace(json.dumps(result, ensure_ascii=False)[1:-1], LABELS["removed"])
            if text != row["data"]:
                conn.execute("UPDATE traces SET data = ? WHERE id = ?", (text, row["id"]))
    return {"probes": probes, "requests": changed}


def _is_document_text(segment: dict, text: str) -> bool:
    if segment["source"] in ("document", "retrieval"):
        return True
    return ((segment.get("meta") or {}).get("tool_round") == "result"
            and text.startswith('<tool_result name="kb_search"'))


def _redact(data: dict) -> bool:
    """Replace the document's text in one stored chat trace; True if any."""
    segments = data.get("segments") or []
    texts = segment_texts(data)
    hit = [i for i, (s, t) in enumerate(zip(segments, texts)) if _is_document_text(s, t)
           and t not in (LABELS["removed"], LABELS["result_removed"].format(name="kb_search"))]
    for c in (data.get("retrieval") or {}).get("candidates") or []:
        c["text"] = LABELS["removed"]
    for r in data.get("tool_rounds") or []:
        if r.get("name") == "kb_search":
            r["result"] = LABELS["result_removed"].format(name="kb_search")
    if not hit:
        return bool(data.get("retrieval") or data.get("tool_rounds"))
    for i in hit:
        texts[i] = (LABELS["result_removed"].format(name="kb_search")
                    if segments[i]["source"] not in ("document", "retrieval") else LABELS["removed"])
    messages = trace_messages(data)
    rebuilt = [dict(m, content="") for m in messages]
    for s, t in zip(segments, texts):
        rebuilt[s["message"]]["content"] += t
    ends: dict[int, int] = {}
    for s, t in zip(segments, texts):
        if "text" in s:
            s["text"] = t
        else:
            s["start"] = ends.get(s["message"], 0)
            s["end"] = ends[s["message"]] = s["start"] + utf16_len(t)
    if data.get("payload"):
        data["payload"]["messages"] = rebuilt
    if "messages" in data:
        data["messages"] = rebuilt
    data["redacted"] = {"what": "document", "at": now_iso()}
    return True


def purge_activity(resource_link_id: str, consumer_guid: str) -> dict:
    """Everything the workshop stored for an activity's students (the
    teacher's "delete all student data"). Students are the users enrolled
    by a student launch; a teacher is never enrolled, so their own trial run
    is kept and "teacher first" stays satisfied."""
    with get_conn() as conn:
        users = [r[0] for r in conn.execute(
            "SELECT user_id FROM enrollments WHERE resource_link_id = ? AND consumer_guid = ?",
            (resource_link_id, consumer_guid))]
    for uid in users:
        purge_student(uid, resource_link_id, consumer_guid)
    return {"students": len(users)}


def sweep(now: datetime | None = None) -> dict:
    """The opt-in automatic deletion. Returns what was removed."""
    days = retention_days()
    if days is None:
        return {"enabled": False}
    cutoff = ((now or datetime.now(timezone.utc)) - timedelta(days=days)).isoformat(timespec="seconds")
    with get_conn() as conn:
        # Last use per student and activity: the latest of their design edits,
        # turns, reflection and consent.
        stale = conn.execute(
            """SELECT user_id, resource_link_id, consumer_guid, MAX(at) AS last FROM (
                 SELECT user_id, resource_link_id, consumer_guid, updated_at AS at FROM student_assistant
                 UNION ALL SELECT user_id, resource_link_id, consumer_guid, created_at FROM turns
                 UNION ALL SELECT user_id, resource_link_id, consumer_guid, updated_at FROM reflections
                 UNION ALL SELECT user_id, resource_link_id, consumer_guid, decided_at FROM consent)
               GROUP BY user_id, resource_link_id, consumer_guid HAVING last < ?""",
            (cutoff,)).fetchall()
    for r in stale:
        purge_student(r["user_id"], r["resource_link_id"], r["consumer_guid"])
    # Enrollments (and the grade rows) of students who have not launched for
    # that long either, and whose work is gone.
    with get_conn() as conn:
        gone = conn.execute(
            """SELECT user_id, resource_link_id, consumer_guid FROM enrollments e
               WHERE last_launch_at < ? AND NOT EXISTS (
                 SELECT 1 FROM student_assistant a WHERE a.user_id = e.user_id
                   AND a.resource_link_id = e.resource_link_id AND a.consumer_guid = e.consumer_guid)
               AND NOT EXISTS (
                 SELECT 1 FROM turns t WHERE t.user_id = e.user_id
                   AND t.resource_link_id = e.resource_link_id AND t.consumer_guid = e.consumer_guid)""",
            (cutoff,)).fetchall()
        for r in gone:
            for table in ("grades", "enrollments"):
                conn.execute(f"DELETE FROM {table} WHERE {_SCOPE}", tuple(r))
    result = {"enabled": True, "days": days, "students": len(stale), "enrollments": len(gone)}
    if stale or gone:
        logger.info("retention sweep: %s", result)
    return result


def expire_sessions(now: datetime | None = None) -> int:
    """Sessions last 8 hours and are never renewed; a day after they end
    they go (X13). Admin sessions too."""
    cutoff = ((now or datetime.now(timezone.utc)) - timedelta(days=1)).isoformat(timespec="seconds")
    with get_conn() as conn:
        n = conn.execute("DELETE FROM sessions WHERE expires_at < ?", (cutoff,)).rowcount
        conn.execute("DELETE FROM admin_sessions WHERE expires_at < ?", (cutoff,))
    return n


# Every table with a user_id: a user none of them refers to is forgotten.
_USER_REFERENCES = ("sessions", "enrollments", "grades", "instructors", "student_assistant",
                    "turns", "traces", "reflections", "feedback", "consent", "consent_log",
                    "kb_collections", "messages")


def forget_people(now: datetime | None = None) -> int:
    """Delete the users no row refers to any more, and with them the name,
    username and email the LMS sent (X13). A teacher who set up an activity
    stays (activities.created_by). Users created in the last hour stay too:
    a launch creates the user a moment before its session."""
    refs = " AND ".join(f"NOT EXISTS (SELECT 1 FROM {t} WHERE {t}.user_id = users.id)"
                        for t in _USER_REFERENCES)
    settled = ((now or datetime.now(timezone.utc)) - timedelta(hours=1)).isoformat(timespec="seconds")
    with get_conn() as conn:
        return conn.execute(
            f"""DELETE FROM users WHERE {refs} AND created_at < ?
                AND NOT EXISTS (SELECT 1 FROM activities a WHERE a.created_by = users.id)""",
            (settled,)).rowcount


def daily() -> dict:
    """What main.py runs at startup and once a day."""
    return {"kb_trash": empty_kb_trash(), "sweep": sweep(), "sessions": expire_sessions(),
            "people": forget_people()}
