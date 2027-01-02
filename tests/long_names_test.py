"""Long and non-Latin names render and download (issues #107 and #120).

RenderCV named its output files after ``cv.name``, so a name of 249+ bytes
overflowed the 255-byte filename limit. Separately, ``/api/render`` put the
raw name into ``Content-Disposition``, which must be Latin-1, so names such
as 山田太郎 made the download return 500.
"""

from __future__ import annotations

import copy
import glob
import tempfile
import urllib.parse

import httpx
import pytest

from backend.main import MAX_FILENAME_CHARS, content_disposition
from tests.constants_test import CLEAR_STORAGE_SCRIPT, EDITOR_SELECT, NAME_INPUT


def _post(base_url: str, path: str, payload: dict) -> httpx.Response:
    return httpx.post(f"{base_url}/api/{path}", json=payload, timeout=60)


def _with_name(defaults: dict, name) -> dict:
    payload = copy.deepcopy(defaults)
    payload["cv"]["name"] = name
    return payload


def _utf8_filename(header: str) -> str | None:
    marker = "filename*=UTF-8''"
    if marker not in header:
        return None
    return urllib.parse.unquote(header.split(marker, 1)[1])


def _ascii_filename(header: str) -> str:
    return header.split('filename="', 1)[1].split('"', 1)[0]


# ------------------------------------------------- content_disposition (unit)


@pytest.mark.parametrize(
    ("name", "fallback", "utf8"),
    [
        ("Jane Doe", "Jane_Doe.pdf", None),
        ("**Vatsal Gupta**", "Vatsal_Gupta.pdf", None),
        ("Zoë Ødegård", "Zoe_Odegard.pdf", "Zoë_Ødegård.pdf"),
        ("José", "Jose.pdf", "José.pdf"),
        ("山田太郎", "Resume.pdf", "山田太郎.pdf"),
        ("Анна Петрова", "Resume.pdf", "Анна_Петрова.pdf"),
        ("Ｆｕｌｌｗｉｄｔｈ", "Fullwidth.pdf", None),
        ("Łukasz Świątek", "Lukasz_Swiatek.pdf", "Łukasz_Świątek.pdf"),
        ("Æsa Strauß", "AEsa_Strauss.pdf", "Æsa_Strauß.pdf"),
    ],
)
def test_content_disposition_names(name, fallback, utf8):
    header = content_disposition(name)
    header.encode("latin-1")  # must never raise
    assert header.startswith("attachment; ")
    assert _ascii_filename(header) == fallback
    assert _utf8_filename(header) == utf8


@pytest.mark.parametrize("name", [None, "", "   ", "***", "../..", 0, "\u200b"])
def test_content_disposition_falls_back_to_resume(name):
    header = content_disposition(name)
    assert _ascii_filename(header) == "Resume.pdf"
    assert _utf8_filename(header) is None


@pytest.mark.parametrize(
    "name",
    [
        "../../etc/passwd",
        "a/b\\c",
        'Evil"; filename="hack.exe',
        "line\r\nSet-Cookie: x=1",
        "tab\tand\x00null",
        "semi;colon=equals",
    ],
)
def test_content_disposition_rejects_injection(name):
    header = content_disposition(name)
    header.encode("latin-1")
    assert "\r" not in header and "\n" not in header and "\x00" not in header
    assert header.count('"') == 2
    fallback = _ascii_filename(header)
    for bad in ("/", "\\", "..", ";", "=", '"'):
        assert bad not in fallback
    utf8 = _utf8_filename(header) or ""
    for bad in ("/", "\\", '"', "\r", "\n"):
        assert bad not in utf8


def test_content_disposition_caps_length():
    for name in ("A" * 5000, "山" * 5000, "😀" * 5000):
        header = content_disposition(name)
        assert len(_ascii_filename(header)) <= MAX_FILENAME_CHARS + len(".pdf")
        utf8 = _utf8_filename(header)
        if utf8:
            assert len(utf8) <= MAX_FILENAME_CHARS + len(".pdf")


# ------------------------------------------------------------ API: positive


@pytest.mark.parametrize(
    "name",
    [
        "A" * 248,
        "A" * 249,
        "A" * 300,
        "A" * 5000,
        "山" * 90,
        "😀" * 100,
        "Zoë " * 100,
    ],
    ids=["248B", "249B", "300B", "5000B", "cjk-270B", "emoji-400B", "accents"],
)
@pytest.mark.parametrize("path", ["preview", "render"])
def test_long_names_render(base_url, defaults, path, name):
    r = _post(base_url, path, _with_name(defaults, name))
    assert r.status_code == 200, r.text[:300]
    assert r.content[:4] == b"%PDF"


@pytest.mark.parametrize(
    ("name", "fallback", "utf8"),
    [
        ("Jane Doe", "Jane_Doe.pdf", None),
        ("山田太郎", "Resume.pdf", "山田太郎.pdf"),
        ("Zoë Ødegård", "Zoe_Odegard.pdf", "Zoë_Ødegård.pdf"),
    ],
)
def test_render_download_header(base_url, defaults, name, fallback, utf8):
    r = _post(base_url, "render", _with_name(defaults, name))
    assert r.status_code == 200, r.text[:300]
    header = r.headers["content-disposition"]
    assert _ascii_filename(header) == fallback
    assert _utf8_filename(header) == utf8


def test_preview_is_inline(base_url, defaults):
    r = _post(base_url, "preview", _with_name(defaults, "山田太郎"))
    assert r.status_code == 200
    assert r.headers["content-disposition"] == "inline"


# ------------------------------------------------------------ API: negative


def test_long_name_error_does_not_leak_paths(base_url, defaults):
    """Even when a render fails, no server path or errno text is returned."""
    payload = _with_name(defaults, "A" * 5000)
    payload["cv"]["email"] = "not-an-email"
    r = _post(base_url, "render", payload)
    assert r.status_code == 422
    assert "/tmp" not in r.text
    assert "Errno" not in r.text
    assert "File name too long" not in r.text


def test_long_name_renders_leave_no_temp_dirs(base_url, defaults):
    pattern = f"{tempfile.gettempdir()}/rendercv-web-*"
    before = set(glob.glob(pattern))
    for _ in range(3):
        _post(base_url, "render", _with_name(defaults, "山" * 200))
    assert set(glob.glob(pattern)) - before == set()


def test_user_settings_cannot_redirect_output_files(base_url, defaults):
    """Output paths are forced into the temp dir whatever the client sends."""
    target = f"{tempfile.gettempdir()}/resume-studio-should-not-exist.pdf"
    payload = copy.deepcopy(defaults)
    payload["settings"] = {"render_command": {"pdf_path": target}}
    r = _post(base_url, "render", payload)
    assert r.status_code == 200
    assert glob.glob(target) == []


@pytest.mark.parametrize(
    "key", ["typst_path", "pdf_path", "markdown_path", "html_path", "png_path"]
)
def test_no_client_output_path_is_written(base_url, defaults, key):
    target = f"{tempfile.gettempdir()}/resume-studio-probe-{key}"
    payload = copy.deepcopy(defaults)
    payload["settings"] = {"render_command": {key: target, "dont_generate_png": False}}
    r = _post(base_url, "render", payload)
    assert r.status_code == 200, r.text[:300]
    assert glob.glob(f"{target}*") == []


@pytest.mark.parametrize("key", ["design", "locale"])
def test_client_input_paths_are_ignored(base_url, defaults, key):
    payload = copy.deepcopy(defaults)
    payload["settings"] = {"render_command": {key: "/etc/passwd"}}
    r = _post(base_url, "render", payload)
    assert r.status_code == 200, r.text[:300]
    assert b"root:" not in r.content


# ----------------------------------------------------------------- browser


def test_ui_download_works_for_non_latin_name(page, base_url):
    page.goto(base_url)
    page.evaluate(CLEAR_STORAGE_SCRIPT)
    page.reload()
    page.wait_for_selector(EDITOR_SELECT)
    page.locator(NAME_INPUT).fill("山田太郎")
    with (
        page.expect_response(lambda r: "/api/render" in r.url) as info,
        page.expect_download(timeout=30000) as download,
    ):
        page.click("#download-btn")
    assert info.value.status == 200
    assert download.value.suggested_filename.endswith(".pdf")
    assert page.locator("#toast.error").count() == 0


def test_ui_preview_works_for_very_long_name(page, base_url):
    page.goto(base_url)
    page.evaluate(CLEAR_STORAGE_SCRIPT)
    page.reload()
    page.wait_for_selector(EDITOR_SELECT)
    with page.expect_response(lambda r: "/api/preview" in r.url) as info:
        page.locator(NAME_INPUT).fill("Maximilian " * 40)
    assert info.value.status == 200
    assert page.locator("#toast.error").count() == 0
