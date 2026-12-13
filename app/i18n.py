"""The server's own pages in the wizard's four languages (X26): the page a
student waits on, and the teacher's setup, dashboard and student pages.

The language is the LMS's (`?lang=`, which the launch adds from
`launch_presentation_locale` and the pages pass on in their links, as the
wizard reads it, C6), else the browser's (Accept-Language), else English.
The texts are in app/locales/<lang>.json, flat keys; a key missing in a
language falls back to English. The /admin console stays in English: it is
for whoever deploys the tool."""

import json
import os

LANGS = ("en", "es", "ca", "eu")
_DIR = os.path.join(os.path.dirname(__file__), "locales")
_CATALOG = {lang: json.load(open(os.path.join(_DIR, f"{lang}.json"), encoding="utf-8"))
            for lang in LANGS}


def _base(tag: str) -> str | None:
    code = tag.strip().replace("_", "-").split("-")[0].lower()
    return code if code in LANGS else None


def pick(request) -> str:
    """The language of this request's page."""
    if lang := _base(request.query_params.get("lang") or ""):
        return lang
    for part in (request.headers.get("accept-language") or "").split(","):
        if lang := _base(part.split(";")[0]):
            return lang
    return "en"


def text(lang: str, key: str, **values) -> str:
    template = _CATALOG.get(lang, {}).get(key) or _CATALOG["en"][key]
    return template.format(**values) if values else template


def context(request) -> dict:
    """What every template gets: the language, and `t` to look texts up."""
    lang = pick(request)
    return {"lang": lang, "t": lambda key, **values: text(lang, key, **values)}
