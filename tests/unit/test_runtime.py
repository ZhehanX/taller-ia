"""How the tool runs: /healthz, the database connections, the image (X40)."""

import pathlib
import sqlite3
import threading

import httpx
import pytest

from app import db, lamb_client, settings_store

ROOT = pathlib.Path(__file__).parents[2]


def test_healthz_checks_the_database(client, monkeypatch):
    r = client.get("/healthz")
    assert r.status_code == 200 and r.json() == {"status": "ok", "checks": {"database": "ok"}}

    def broken():
        raise sqlite3.OperationalError("disk I/O error")
    monkeypatch.setattr(db, "get_conn", broken)
    r = client.get("/healthz")
    assert r.status_code == 503 and r.json()["checks"]["database"].startswith("failed")


def test_healthz_deep_asks_lamb_and_the_kb_server(client, monkeypatch):
    r = client.get("/healthz?deep=1").json()
    assert r["checks"] == {"database": "ok", "lamb": "not configured", "kb_server": "not configured"}

    settings_store.set_value("lamb_api_base", "http://lamb.test")
    settings_store.set_value("lamb_api_key", "k")

    def down(request):
        raise httpx.ConnectError("refused")
    monkeypatch.setattr(lamb_client, "_TRANSPORT", httpx.MockTransport(down))
    r = client.get("/healthz?deep=1")
    assert r.status_code == 503 and r.json()["checks"]["lamb"].startswith("unreachable")
    monkeypatch.setattr(lamb_client, "_TRANSPORT", httpx.MockTransport(
        lambda request: httpx.Response(200, json={"data": []})))
    assert client.get("/healthz?deep=1").json()["checks"]["lamb"] == "ok"


def test_a_thread_keeps_its_connection():
    """X40: every call used to open and close a connection."""
    with db.get_conn() as a:
        pass
    with db.get_conn() as b:
        pass
    assert a is b, "the same thread reuses its connection"
    other = []
    t = threading.Thread(target=lambda: other.append(db.get_conn().__enter__()))
    t.start()
    t.join()
    assert other[0] is not a, "each thread has its own"


def test_a_failure_still_rolls_its_transaction_back():
    uid = db.upsert_user("u1", "g", "u1", "A", "")
    with pytest.raises(RuntimeError):
        with db.get_conn() as conn:
            conn.execute("UPDATE users SET full_name = 'B' WHERE id = ?", (uid,))
            raise RuntimeError("half-way")
    with db.get_conn() as conn:
        assert conn.execute("SELECT full_name FROM users WHERE id = ?", (uid,)).fetchone()[0] == "A"


def test_the_image_does_not_run_as_root():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "useradd" in dockerfile and "HEALTHCHECK" in dockerfile
    assert "ENTRYPOINT [\"tool-entrypoint\"]" in dockerfile
    script = (ROOT / "docker" / "entrypoint.sh").read_text(encoding="utf-8")
    assert "setpriv --reuid=tool --regid=tool" in script
    assert "*.sh text eol=lf" in (ROOT / ".gitattributes").read_text(encoding="utf-8")
