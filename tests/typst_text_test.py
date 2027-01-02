"""Text that looks like Typst syntax renders literally (issue #108).

RenderCV passed raw-HTML-looking text such as ``<Project X>`` to Typst
unescaped, where ``<...>`` is label syntax, and left lone backticks
unescaped. Inputs failed with "unclosed label" / "unclosed delimiter" or,
for ``<Project>``, silently disappeared from the PDF.
"""

from __future__ import annotations

import copy
import pathlib

import httpx
import pytest

# markdown_to_typst reads the parser state at call time, so the hardening
# applied when backend.rendercv_service is imported covers it.
from rendercv.renderer.templater.markdown_parser import markdown_to_typst

from backend import rendercv_service
from tests.constants_test import CLEAR_STORAGE_SCRIPT, EDITOR_SELECT, SUMMARY_TEXTAREA

TRICKY_TEXT = [
    "Worked on <Project X>",
    "Led <Project> rollout",
    "Used <b>tags</b> here",
    "a <b c> d",
    "<div>block</div>",
    "<!-- comment -->",
    "<img src=x onerror=alert(1)>",
    "Odd ` tick",
    "`",
    "use `x and `y` and z",
    "5 > 3 < 4",
    "<>",
    "<<double>>",
]


def _render(base_url: str, payload: dict) -> httpx.Response:
    return httpx.post(f"{base_url}/api/preview", json=payload, timeout=60)


def _set_field(payload: dict, field: str, text: str) -> None:
    cv = payload["cv"]
    sections = cv["sections"]
    if field == "headline":
        cv["headline"] = text
    elif field == "location":
        cv["location"] = text
    elif field == "summary":
        sections["summary"] = [text]
    elif field == "skill":
        sections["skills"][0]["details"] = text
    elif field == "highlight":
        sections["experience"][0]["highlights"] = [text]
    elif field == "position":
        sections["experience"][0]["position"] = text
    elif field == "certification":
        sections["certifications"][0]["bullet"] = text
    else:  # pragma: no cover - test bug
        raise AssertionError(field)


# ------------------------------------------------------ parser unit tests


@pytest.mark.parametrize(
    ("text", "typst"),
    [
        ("Worked on <Project X>", "Worked on \\<Project X\\>"),
        ("<Project>", "\\<Project\\>"),
        ("<b>bold</b>", "\\<b\\>bold\\<\\/b\\>"),
        ("<div>x</div>", "\\<div\\>x\\<\\/div\\>"),
        ("`", "\\`"),
        ("use `x", "use \\`x"),
        ("a ` b ` c ` d", "a `b` c \\` d"),
        ("5 > 3 < 4", "5 \\> 3 \\< 4"),
    ],
)
def test_special_characters_are_escaped(text, typst):
    assert markdown_to_typst(text) == typst


@pytest.mark.parametrize(
    ("text", "typst"),
    [
        ("**bold**", "#strong[bold]"),
        ("*italic*", "#emph[italic]"),
        ("[site](https://x.y)", '#link("https://x.y")[site]'),
        ("`code`", "`code`"),
        ("`one` and `two`", "`one` and `two`"),
        ("<https://x.y>", '#link("https://x.y")[https:\\/\\/x.y]'),
        ("AT&T", "AT&T"),
    ],
)
def test_markdown_formatting_still_works(text, typst):
    assert markdown_to_typst(text) == typst


def test_hardening_is_idempotent():
    rendercv_service._harden_markdown_parser()
    rendercv_service._harden_markdown_parser()
    assert markdown_to_typst("`") == "\\`"
    assert markdown_to_typst("<a>") == "\\<a\\>"


def test_backticks_inside_code_spans_are_not_escaped():
    assert markdown_to_typst("run `a\\b` now") == "run `a\\b` now"


# ------------------------------------------------------------ API: positive


@pytest.mark.parametrize("text", TRICKY_TEXT)
def test_tricky_text_renders_in_headline(base_url, defaults, text):
    payload = copy.deepcopy(defaults)
    _set_field(payload, "headline", text)
    r = _render(base_url, payload)
    assert r.status_code == 200, r.text[:300]
    assert r.content[:4] == b"%PDF"


@pytest.mark.parametrize(
    "field",
    ["location", "summary", "skill", "highlight", "position", "certification"],
)
@pytest.mark.parametrize("text", ["Worked on <Project X>", "Odd ` tick"])
def test_tricky_text_renders_in_every_field(base_url, defaults, field, text):
    payload = copy.deepcopy(defaults)
    _set_field(payload, field, text)
    r = _render(base_url, payload)
    assert r.status_code == 200, f"{field}: {r.text[:300]}"


def test_all_tricky_text_at_once(base_url, defaults):
    payload = copy.deepcopy(defaults)
    payload["cv"]["sections"]["experience"][0]["highlights"] = TRICKY_TEXT
    r = _render(base_url, payload)
    assert r.status_code == 200, r.text[:300]


def test_markdown_in_fields_still_renders(base_url, defaults):
    payload = copy.deepcopy(defaults)
    payload["cv"]["sections"]["experience"][0]["highlights"] = [
        "**Bold** and *italic* with [a link](https://example.com)",
        "Ran `kubectl apply` daily",
    ]
    r = _render(base_url, payload)
    assert r.status_code == 200, r.text[:300]


# ------------------------------------------------------------ API: negative


@pytest.mark.parametrize(
    "text",
    [
        '#read("/etc/hostname")',
        '#read("../../../../etc/hostname")',
        '#include("/etc/hostname")',
        '#image("/etc/hostname")',
    ],
)
def test_typst_cannot_read_server_files(base_url, defaults, text):
    hostname = pathlib.Path("/etc/hostname").read_text().strip()
    payload = copy.deepcopy(defaults)
    _set_field(payload, "headline", text)
    r = _render(base_url, payload)
    assert r.status_code == 422
    assert hostname not in r.text


@pytest.mark.parametrize("text", ["<", ">", "`" * 3, "<" * 50, "`" * 51])
def test_degenerate_input_does_not_crash(base_url, defaults, text):
    payload = copy.deepcopy(defaults)
    _set_field(payload, "highlight", text)
    r = _render(base_url, payload)
    assert r.status_code == 200, r.text[:300]


# ----------------------------------------------------------------- browser


@pytest.mark.parametrize("text", ["Worked on <Project X>", "Odd ` tick"])
def test_ui_preview_accepts_tricky_text(page, base_url, text):
    page.goto(base_url)
    page.evaluate(CLEAR_STORAGE_SCRIPT)
    page.reload()
    page.wait_for_selector(EDITOR_SELECT)
    with page.expect_response(lambda r: "/api/preview" in r.url) as info:
        page.locator(SUMMARY_TEXTAREA).first.fill(text)
    assert info.value.status == 200, info.value.text()
    page.wait_for_timeout(300)
    assert page.locator("#toast.error").count() == 0
