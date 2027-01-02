"""API errors are clear and never expose server internals (issue #111).

Before: ``{}`` returned ``["'theme'"]`` (a bare KeyError), an unknown theme
returned RenderCV's "custom theme folder /tmp/rendercv-web-…/nope does not
exist", Typst errors could contain the temp path, and a non-object
``settings`` crashed with a raw AttributeError (500).
"""

from __future__ import annotations

import copy
import logging
import pathlib

import httpx
import pytest

from backend import rendercv_service
from backend.rendercv_service import (
    GENERIC_RENDER_ERROR,
    RenderError,
    _scrub,
    get_themes,
    render_cv,
)

LEAK_MARKERS = (
    "/tmp",
    "rendercv-web-",
    "Traceback",
    "Errno",
    "KeyError",
    "site-packages",
)


def _post(base_url: str, payload, path: str = "render") -> httpx.Response:
    return httpx.post(f"{base_url}/api/{path}", json=payload, timeout=60)


def _errors(r: httpx.Response) -> list[str]:
    body = r.json()
    assert set(body) == {"detail", "errors"}
    assert isinstance(body["errors"], list) and body["errors"]
    return body["errors"]


def _assert_no_leak(text: str, echoed: object = "") -> None:
    """No server internals in the response; the client's own input may echo."""
    for marker in LEAK_MARKERS:
        if marker in str(echoed):
            continue
        assert marker not in text, f"{marker!r} leaked in {text!r}"


# ------------------------------------------------------ envelope validation


@pytest.mark.parametrize("path", ["render", "preview"])
def test_empty_object_asks_for_a_theme(base_url, path):
    r = _post(base_url, {}, path)
    assert r.status_code == 422
    (message,) = _errors(r)
    assert message.startswith("design.theme: is required.")
    assert "engineeringresumes" in message
    _assert_no_leak(r.text)


def test_missing_theme_lists_available_themes(base_url, defaults):
    payload = copy.deepcopy(defaults)
    payload["design"].pop("theme")
    r = _post(base_url, payload)
    assert r.status_code == 422
    (message,) = _errors(r)
    for theme in get_themes():
        assert theme in message


@pytest.mark.parametrize(
    "theme", ["nope", "../../etc", "/tmp/x", 5, ["classic"], {"a": 1}, "", "CLASSIC"]
)
def test_unknown_theme_is_reported_without_paths(base_url, defaults, theme):
    payload = copy.deepcopy(defaults)
    payload["design"]["theme"] = theme
    r = _post(base_url, payload)
    assert r.status_code == 422
    (message,) = _errors(r)
    assert message.startswith("design.theme: unknown theme")
    _assert_no_leak(r.text, echoed=theme)


def test_unknown_theme_name_is_truncated(base_url, defaults):
    payload = copy.deepcopy(defaults)
    payload["design"]["theme"] = "x" * 5000
    r = _post(base_url, payload)
    assert r.status_code == 422
    assert len(r.text) < 1000


@pytest.mark.parametrize("block", ["cv", "design", "locale", "settings"])
@pytest.mark.parametrize("value", ["text", 5, [1, 2], True])
def test_non_object_block_is_a_clear_422(base_url, defaults, block, value):
    payload = copy.deepcopy(defaults)
    payload[block] = value
    r = _post(base_url, payload)
    assert r.status_code == 422, r.text
    assert f"{block}: must be an object." in _errors(r)
    _assert_no_leak(r.text)


@pytest.mark.parametrize("value", ["x", 1, [1]])
def test_non_object_render_command_is_a_clear_422(base_url, defaults, value):
    payload = copy.deepcopy(defaults)
    payload["settings"] = {"render_command": value}
    r = _post(base_url, payload)
    assert r.status_code == 422
    assert _errors(r) == ["settings.render_command: must be an object."]


@pytest.mark.parametrize("block", ["locale", "settings"])
@pytest.mark.parametrize("value", [None, {}, "missing"])
def test_empty_optional_blocks_are_allowed(base_url, defaults, block, value):
    payload = copy.deepcopy(defaults)
    if value == "missing":
        payload.pop(block)
    else:
        payload[block] = value
    r = _post(base_url, payload)
    assert r.status_code == 200, r.text[:300]


def test_invalid_locale_still_reports_the_field(base_url, defaults):
    payload = copy.deepcopy(defaults)
    payload["locale"] = {"language": "klingon"}
    r = _post(base_url, payload)
    assert r.status_code == 422
    assert any(m.startswith("locale") for m in _errors(r))


def test_every_theme_still_renders(base_url, defaults):
    for theme in get_themes():
        payload = copy.deepcopy(defaults)
        payload["design"] = {"theme": theme}
        r = _post(base_url, payload, "preview")
        assert r.status_code == 200, f"{theme}: {r.text[:200]}"


# ------------------------------------------------------- message scrubbing


def test_typst_error_keeps_the_useful_message(base_url, defaults):
    payload = copy.deepcopy(defaults)
    payload["cv"]["headline"] = '#read("/etc/hostname")'
    r = _post(base_url, payload)
    assert r.status_code == 422
    (message,) = _errors(r)
    assert message.startswith("file not found")
    assert "etc/hostname" in message
    _assert_no_leak(r.text)


def test_schema_errors_keep_field_locations(base_url, defaults):
    payload = copy.deepcopy(defaults)
    payload["cv"]["email"] = "not-an-email"
    payload["cv"]["sections"] = [1, 2]
    r = _post(base_url, payload)
    assert r.status_code == 422
    assert any(m.startswith("cv.sections:") for m in _errors(r))
    _assert_no_leak(r.text)


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        (
            "file not found (searched at {w}/out/etc/x)",
            "file not found (searched at etc/x)",
        ),
        ("folder `{w}/nope` missing", "folder `nope` missing"),
        ("in {w}", "in "),
        ("other /tmp/rendercv-web-abc123/out/a.typ", "other a.typ"),
        ("nothing to hide", "nothing to hide"),
    ],
)
def test_scrub_removes_temp_paths(tmp_path, message, expected):
    workdir = tmp_path / "rendercv-web-test"
    assert _scrub(message.format(w=workdir), workdir) == expected


# -------------------------------------------------- unexpected exceptions


def test_unexpected_error_is_generic_and_logged(monkeypatch, caplog, defaults):
    def boom(*_args, **_kwargs):
        raise KeyError("secret-internal-key at /srv/app/private.py")

    monkeypatch.setattr(rendercv_service, "build_rendercv_dictionary_and_model", boom)
    with (
        caplog.at_level(logging.ERROR, logger="backend.rendercv_service"),
        pytest.raises(RenderError) as info,
    ):
        render_cv(copy.deepcopy(defaults))
    assert info.value.errors == [GENERIC_RENDER_ERROR]
    assert "secret-internal-key" in caplog.text  # detail kept server-side


def test_unexpected_oserror_is_generic(monkeypatch, defaults):
    def boom(*_args, **_kwargs):
        raise OSError(36, "File name too long", "/tmp/rendercv-web-x/out/a")

    monkeypatch.setattr(rendercv_service, "generate_typst", boom)
    with pytest.raises(RenderError) as info:
        render_cv(copy.deepcopy(defaults))
    assert info.value.errors == [GENERIC_RENDER_ERROR]


def test_temp_dir_is_removed_after_any_failure(monkeypatch, defaults):
    created = []
    real_mkdtemp = rendercv_service.tempfile.mkdtemp

    def tracking_mkdtemp(*args, **kwargs):
        path = real_mkdtemp(*args, **kwargs)
        created.append(pathlib.Path(path))
        return path

    def boom(*_args, **_kwargs):
        raise RuntimeError("fail")

    monkeypatch.setattr(rendercv_service.tempfile, "mkdtemp", tracking_mkdtemp)
    monkeypatch.setattr(rendercv_service, "generate_pdf", boom)
    with pytest.raises(RenderError):
        render_cv(copy.deepcopy(defaults))
    assert created and not created[0].exists()


def test_shape_errors_do_not_create_a_temp_dir(monkeypatch):
    def fail(*_args, **_kwargs):
        raise AssertionError("mkdtemp should not be called")

    monkeypatch.setattr(rendercv_service.tempfile, "mkdtemp", fail)
    with pytest.raises(RenderError):
        render_cv({"design": "x"})


# -------------------------------------------------------- request parsing


@pytest.mark.parametrize(
    ("body", "detail"),
    [
        (b"{bad", "Invalid JSON body"),
        (b"", "Invalid JSON body"),
        (b"[1, 2]", "Invalid payload"),
        (b'"text"', "Invalid payload"),
        (b"null", "Invalid payload"),
        (b"42", "Invalid payload"),
    ],
)
def test_malformed_bodies_are_422(base_url, body, detail):
    r = httpx.post(
        f"{base_url}/api/render",
        content=body,
        headers={"content-type": "application/json"},
        timeout=30,
    )
    assert r.status_code == 422
    assert r.json()["detail"] == detail
    _assert_no_leak(r.text)
