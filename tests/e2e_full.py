"""Full-stack end-to-end test: mock LMS -> this tool -> LAMB, driven with a
real browser.

Exercises the whole loop the way a real deployment runs:
  1. register this tool in the LAMB LTI Test Tool (the mock LMS)
  2. instructor launches -> setup -> dashboard
  3. student launches -> lands in the workshop wizard (tests/e2e_workshop.py
     drives the wizard and its chat; the template's own chat page is gone, X2)
  4. instructor re-launches -> grades the student -> pushes the grade
  5. confirm the mock LMS received the grade (replaceResult round-trip)

Prereqs (all on the host):
  - LAMB up on :9099
  - LAMB LTI Test Tool up on :8001  (uvicorn app:app --port 8001 in
    /opt/lamb-lti-test-tool; default 8000 collides with GLM's llama-server)
  - this tool up on :8090, configured with the LTI creds below

Run:  .venv/bin/python tests/e2e_full.py

The constants below can be overridden from the environment (E2E_LMS_DB,
LTI_CONSUMER_KEY, LTI_SECRET, E2E_SHOTS), so the test also runs on a dev
box that is not laid out like the one above.
"""

import os
import sqlite3
import sys
import tempfile

import httpx
from playwright.sync_api import sync_playwright

LMS = "http://localhost:8001"
TOOL = "http://localhost:8090"
LMS_DB = os.getenv("E2E_LMS_DB", "/opt/lamb-lti-test-tool/lti_platform.db")

CONSUMER_KEY = os.getenv("LTI_CONSUMER_KEY", "lamb-tool-key")
CONSUMER_SECRET = os.getenv("LTI_SECRET", "lamb-tool-secret-2026")
COURSE_ID = 1
TEACHER_UID = 1   # Dr. Alice Smith (role=teacher -> Instructor)
STUDENT_UID = 3   # Charlie Brown  (role=student -> Learner)
SHOTS = os.getenv("E2E_SHOTS", os.path.join(tempfile.gettempdir(), "e2e"))

results = []


def check(name, cond, extra=""):
    results.append((name, bool(cond)))
    print(("PASS" if cond else "FAIL"), name, ("· " + str(extra)) if extra else "")


def q(sql, args=()):
    c = sqlite3.connect(LMS_DB)
    c.row_factory = sqlite3.Row
    rows = c.execute(sql, args).fetchall()
    c.close()
    return rows


# --- phase 1: register this tool in the mock LMS (idempotent) ----------------

def ensure_registered():
    rows = q("SELECT id FROM tool_servers WHERE domain='localhost' AND port=8090")
    if rows:
        server_id = rows[0]["id"]
    else:
        httpx.post(f"{LMS}/tool-servers/add", follow_redirects=True, data={
            "name": "lamb-tool-template", "domain": "localhost", "port": 8090,
            "description": "e2e"})
        server_id = q("SELECT id FROM tool_servers WHERE domain='localhost' AND port=8090")[0]["id"]

    rows = q("SELECT id FROM tools WHERE consumer_key=?", (CONSUMER_KEY,))
    if rows:
        tool_id = rows[0]["id"]
    else:
        httpx.post(f"{LMS}/tools/add", follow_redirects=True, data={
            "name": "LAMB-TOOL-TEMPLATE", "tool_server_id": server_id,
            "launch_path": "/lti/launch", "consumer_key": CONSUMER_KEY,
            "consumer_secret": CONSUMER_SECRET})
        tool_id = q("SELECT id FROM tools WHERE consumer_key=?", (CONSUMER_KEY,))[0]["id"]

    # Remove any prior course-tool for this (course, tool) — the mock LMS has
    # a unique (course_id, tool_id) constraint — then add a FRESH one. The new
    # resource_link_id is one the template has never seen, so every run
    # exercises the true first-time flow: instructor -> setup.
    for row in q("SELECT id FROM course_tools WHERE course_id=? AND tool_id=?", (COURSE_ID, tool_id)):
        httpx.get(f"{LMS}/courses/{COURSE_ID}/tools/{row['id']}/remove", follow_redirects=True)
    httpx.post(f"{LMS}/courses/{COURSE_ID}/tools/add", follow_redirects=True,
               data={"tool_id": tool_id})
    ct_id = q("SELECT id FROM course_tools WHERE course_id=? AND tool_id=? ORDER BY id DESC",
              (COURSE_ID, tool_id))[0]["id"]
    return ct_id


# --- phase 2: find a LAMB assistant that actually answers --------------------

def launch_url(ct_id, uid):
    return f"{LMS}/launch/{ct_id}?user_id={uid}"


def main():
    ct_id = ensure_registered()
    check("registered tool in mock LMS", bool(ct_id), f"course_tool_id={ct_id}")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(ignore_https_errors=True)

        # 1. instructor launch -> setup
        page = ctx.new_page()
        page.goto(launch_url(ct_id, TEACHER_UID))
        page.wait_for_url("**localhost:8090/**", timeout=20000)
        check("instructor lands on tool", "localhost:8090" in page.url, page.url)
        check("instructor -> setup", "/setup" in page.url)

        page.wait_for_selector("input[name=title]")
        # taller-ia: no assistant to pick; the engine is set on /admin (T13).
        page.fill("input[name=title]", "E2E Chat Activity")
        if page.query_selector("input[name=grading_enabled]"):
            page.check("input[name=grading_enabled]")
        page.click("button[type=submit]")
        page.wait_for_url("**/dashboard**", timeout=20000)
        check("setup saved -> dashboard", "/dashboard" in page.url)
        page.screenshot(path=f"{SHOTS}-1-instructor-dashboard.png")

        # 2. student launch -> the workshop wizard. The launch enrolls the
        # student, which is all the roster and the grade passback need.
        sp = ctx.new_page()
        sp.goto(launch_url(ct_id, STUDENT_UID))
        sp.wait_for_url("**localhost:8090/**", timeout=20000)
        check("student -> workshop", "/workshop/?session=" in sp.url, sp.url)
        sp.wait_for_selector('[data-testid="consent"]', timeout=20000)
        sp.screenshot(path=f"{SHOTS}-2-student-workshop.png")

        # 3. instructor re-launch -> dashboard -> grade the student -> send
        page.goto(launch_url(ct_id, TEACHER_UID))
        page.wait_for_url("**localhost:8090/**", timeout=20000)
        check("configured re-launch -> dashboard", "/dashboard" in page.url, page.url)

        page.wait_for_selector("tr[data-user]")
        rows = page.query_selector_all("tr[data-user]")
        # grade the student's row (find by name; roster is students only)
        target = None
        for r in rows:
            if "Charlie" in r.inner_text():
                target = r
                break
        target = target or (rows[0] if rows else None)
        check("student appears in roster", target is not None, f"{len(rows)} row(s)")

        if target:
            target.query_selector(".score").fill("8")
            target.query_selector(".feedback").fill("Good engagement (e2e).")
            target.query_selector("button.save").click()
            page.wait_for_timeout(600)
            # Save -> reload -> save again must keep 8/10 (the template used to
            # show the stored 0-1 value and divide it by ten once more).
            page.reload()
            page.wait_for_selector("tr[data-user]")
            target = [r for r in page.query_selector_all("tr[data-user]") if "Charlie" in r.inner_text()][0]
            shown = target.query_selector(".score").input_value()
            check("reloaded grade still reads 8", shown == "8", shown)
            target.query_selector("button.save").click()
            page.wait_for_timeout(600)
            page.click("#send-all")
            send_text = ""
            for _ in range(20):
                send_text = page.inner_text("#send-result")
                if page.get_attribute("#send-result", "data-sent") is not None:
                    break
                page.wait_for_timeout(500)
            # data-sent: the count, whatever language the page is in (X26).
            check("grade pushed to LMS", page.get_attribute("#send-result", "data-sent") == "1", send_text)
            page.screenshot(path=f"{SHOTS}-3-graded.png")

        browser.close()

    # 4. confirm the mock LMS stored the grade (replaceResult round-trip)
    grows = q("SELECT score, sourced_id, received_at FROM grade_results "
              "WHERE course_tool_id=? ORDER BY id DESC LIMIT 1", (ct_id,))
    check("mock LMS received the grade", bool(grows),
          dict(grows[0]) if grows else "no grade row")
    if grows:
        check("grade value == 0.8", abs(grows[0]["score"] - 0.8) < 0.001, grows[0]["score"])

    failed = [n for n, ok in results if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
    print(f"screenshots: {SHOTS}-1-instructor-dashboard.png, {SHOTS}-2-student-workshop.png, {SHOTS}-3-graded.png")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
