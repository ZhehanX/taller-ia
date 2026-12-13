"""The server's pages and errors in the wizard's four languages (X26, X27)."""

import json
import pathlib
import re

import pytest
from markupsafe import escape
from starlette.requests import Request

from app import i18n
from app.workshop import evaluation, store
from conftest import frames_of, launch  # noqa: E402
from test_workshop_api import _signed_launch  # noqa: E402

TEMPLATES = pathlib.Path(__file__).parents[2] / "app" / "templates"


def request(query="", accept=""):
    headers = [(b"accept-language", accept.encode())] if accept else []
    return Request({"type": "http", "query_string": query.encode(), "headers": headers})


def test_every_language_has_every_text():
    keys = {lang: set(i18n._CATALOG[lang]) for lang in i18n.LANGS}
    assert all(keys[lang] == keys["en"] for lang in i18n.LANGS), "same keys in all four"
    for lang in i18n.LANGS:
        for key, text in i18n._CATALOG[lang].items():
            assert set(re.findall(r"{(\w+)}", text)) == set(re.findall(r"{(\w+)}", i18n._CATALOG["en"][key])), \
                (lang, key)


def test_every_text_the_pages_use_exists():
    used = set()
    for page in TEMPLATES.glob("*.html"):
        used |= set(re.findall(r"""t\('([\w.]+)'""", page.read_text(encoding="utf-8")))
    assert used and used <= set(i18n._CATALOG["en"]), used - set(i18n._CATALOG["en"])


@pytest.mark.parametrize("query, accept, lang", [
    ("lang=ca-ES", "es", "ca"), ("lang=eu", "", "eu"), ("", "es-ES,es;q=0.9", "es"),
    ("lang=fr", "fr-FR, ca;q=0.5", "ca"), ("", "", "en"), ("lang=es_ES", "", "es")])
def test_the_language_is_the_lms_then_the_browser(query, accept, lang):
    assert i18n.pick(request(query, accept)) == lang


def test_the_waiting_page_says_what_it_waits_for(client):
    teacher, _ = launch("Teacher", "t1", instructor=True)
    store.save_settings("link-1", "lms.test", teacher_first=True)
    r = client.post("/lti/launch", data=_signed_launch("Learner", launch_presentation_locale="ca-ES"),
                    follow_redirects=False)
    assert "/waiting?" in r.headers["location"] and "reason=teacher_first" in r.headers["location"]
    page = client.get(r.headers["location"]).text
    assert escape(i18n.text("ca", "waiting.teacher_first")) in page and 'lang="ca"' in page
    student, _ = launch()
    not_set = client.get("/waiting?reason=not_configured&lang=es", headers=student).text
    assert escape(i18n.text("es", "waiting.not_configured")) in not_set


def test_the_teacher_pages_follow_the_lms_language(client):
    teacher, _ = launch("Teacher", "t1", instructor=True)
    launch("Alumna", "u1")
    page = client.get("/dashboard?lang=ca", headers=teacher).text
    assert escape(i18n.text("ca", "dashboard.purge")) in page, "in the LMS language"
    assert "&amp;lang=ca" in page, "and the links keep it"
    setup = client.get("/setup?lang=eu", headers=teacher).text
    assert "Jarraibideak" in setup, "the default rubric in the teacher's language (X27)"
    r = client.post("/setup?lang=es", headers=teacher, data={"title": "T", "rubric": "{no"})
    assert r.json()["error"].startswith("La rúbrica no es JSON válido")


def test_the_default_rubric_is_the_same_in_every_language():
    """X27: a translation, not another rubric."""
    def shape(rubric):
        return [(c["weight"], [lv["score"] for lv in c["levels"]]) for c in rubric["criteria"]]
    en = evaluation.validate_rubric(evaluation.default_rubric("en"))
    for lang in ("es", "ca", "eu"):
        rubric = evaluation.validate_rubric(evaluation.default_rubric(lang))
        assert shape(rubric) == shape(en) and rubric["title"] != en["title"], lang
        assert all(c["description"] and all(lv["description"] for lv in c["levels"])
                   for c in rubric["criteria"])
    assert evaluation.default_rubric("fr") == evaluation.DEFAULT_RUBRIC


def test_errors_carry_a_code_the_spa_can_word(client, lamb):
    """X26: the SPA translates by code; the English message is the fallback."""
    headers, _ = launch()
    lamb["replies"].append(["[Ollama Error] Timeout after 120s"])
    out = frames_of(client.post("/workshop/api/chat", headers=headers, json={"message": "Hola"}))
    assert (out[-1]["data"]["type"], out[-1]["data"]["hint_code"]) == ("model_error", "model_timeout")
    r = client.post("/workshop/api/probe", headers=headers, json={"query": "x"})
    assert (r.json()["code"], r.json()["reason"]) == ("not_ready", "kb_unavailable")
    r = client.post("/workshop/api/document", headers=headers, files={"file": ("a.exe", b"MZ")})
    assert r.json()["code"] == "unsupported" and ".pdf" in r.json()["types"]


def test_spa_locales_have_every_key_in_every_language():
    base = pathlib.Path(__file__).parents[2] / "frontend" / "src" / "lib" / "locales"
    keys = {lang: set(json.loads((base / f"{lang}.json").read_text(encoding="utf-8"))["workshop"])
            for lang in ("en", "es", "ca", "eu")}
    assert all(keys[lang] == keys["en"] for lang in keys)
