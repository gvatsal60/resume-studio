"""Section titles keep the casing the user typed (issue #109).

The frontend ran every title through a title-case helper that lowercased
everything after the first letter, so "AWS Certifications" was sent and
rendered as "Aws Certifications". RenderCV already keeps any key with a
space or capital letter as-is, so titles are now sent exactly as typed.
"""

from __future__ import annotations

import copy
import json

import httpx
import pytest
from rendercv.schema.models.cv.section import dictionary_key_to_proper_section_title

from tests.constants_test import CLEAR_STORAGE_SCRIPT, EDITOR_SELECT, TITLE_INPUT

PREVIEW_READY = (
    "() => (document.getElementById('preview').src || '').startsWith('blob:')"
)

CASED_TITLES = [
    "AWS Certifications",
    "iOS Projects",
    "GitHub Contributions",
    "PhD Research",
    "B.Sc. Thesis",
    "C++ & CUDA",
    "McKinsey Engagements",
    "Über Projects",
    "ML/AI Work",
    "SRE On-Call",
]

KEYS_FOR_PARITY = [
    "summary",
    "experience",
    "education_and_training",
    "projects_in_progress",
    "a_tale_of_two_cities",
    "work_at_acme",
    "skills_for_the_web",
    "AWS Certifications",
    "aws certifications",
    "iOS",
    "Mixed_Case",
    "x",
    "über_projects",
    "",
]


def _fresh(page, base_url):
    page.goto(base_url)
    page.evaluate(CLEAR_STORAGE_SCRIPT)
    page.reload()
    page.wait_for_selector(EDITOR_SELECT)
    page.wait_for_function(PREVIEW_READY, timeout=20000)


def _payload_keys(page, action):
    with page.expect_response(lambda r: "/api/preview" in r.url) as info:
        action()
    assert info.value.status == 200, info.value.text()
    return list(info.value.request.post_data_json["cv"]["sections"])


def _titles(page):
    return [t.input_value() for t in page.locator(TITLE_INPUT).all()]


def _load_with_section_keys(page, base_url, keys):
    """Serve /api/defaults with the given section keys, then load the app."""
    defaults = httpx.get(f"{base_url}/api/defaults", timeout=30).json()
    entries = list(defaults["cv"]["sections"].values())
    defaults["cv"]["sections"] = {
        key: copy.deepcopy(entries[i % len(entries)]) for i, key in enumerate(keys)
    }
    page.route(
        "**/api/defaults",
        lambda route: route.fulfill(
            status=200, content_type="application/json", body=json.dumps(defaults)
        ),
    )
    _fresh(page, base_url)


# ---------------------------------------------------------------- positive


@pytest.mark.parametrize("title", CASED_TITLES)
def test_typed_title_is_sent_exactly(page, base_url, title):
    _fresh(page, base_url)
    keys = _payload_keys(page, lambda: page.locator(TITLE_INPUT).first.fill(title))
    assert keys[0] == title
    assert page.locator(TITLE_INPUT).first.input_value() == title


@pytest.mark.parametrize("title", CASED_TITLES)
def test_rendercv_keeps_cased_titles(title):
    """The heading RenderCV prints for a key is the key itself."""
    assert dictionary_key_to_proper_section_title(title) == title


def test_cased_titles_render(base_url, defaults):
    payload = copy.deepcopy(defaults)
    entries = payload["cv"]["sections"]["certifications"]
    payload["cv"]["sections"] = {t: copy.deepcopy(entries) for t in CASED_TITLES}
    r = httpx.post(f"{base_url}/api/preview", json=payload, timeout=60)
    assert r.status_code == 200, r.text[:300]


@pytest.mark.parametrize("key", KEYS_FOR_PARITY)
def test_loaded_key_matches_rendercv_heading(page, base_url, key):
    """The editor shows the same heading RenderCV will print."""
    _fresh(page, base_url)
    shown = page.evaluate("(k) => sectionKeyToTitle(k)", key)
    assert shown == dictionary_key_to_proper_section_title(key)


def test_default_titles_are_unchanged(page, base_url):
    _fresh(page, base_url)
    titles = _titles(page)
    assert titles[:3] == ["Summary", "Skills", "Experience"]


def test_snake_case_keys_load_as_readable_titles(page, base_url):
    _load_with_section_keys(
        page, base_url, ["education_and_training", "AWS Certifications"]
    )
    assert _titles(page) == ["Education and Training", "AWS Certifications"]


def test_cased_title_survives_reload(page, base_url):
    _fresh(page, base_url)
    _payload_keys(page, lambda: page.locator(TITLE_INPUT).first.fill("AWS Certs"))
    page.reload()
    page.wait_for_selector(TITLE_INPUT)
    assert page.locator(TITLE_INPUT).first.input_value() == "AWS Certs"


# ---------------------------------------------------------------- negative


def test_surrounding_spaces_are_trimmed_in_payload(page, base_url):
    _fresh(page, base_url)
    keys = _payload_keys(page, lambda: page.locator(TITLE_INPUT).first.fill("  AWS  "))
    assert keys[0] == "AWS"


def test_lowercase_multiword_title_is_not_forced_to_title_case(page, base_url):
    _fresh(page, base_url)
    keys = _payload_keys(
        page, lambda: page.locator(TITLE_INPUT).first.fill("aws certifications")
    )
    assert keys[0] == "aws certifications"


def test_title_is_not_uppercased_or_lowercased(page, base_url):
    _fresh(page, base_url)
    for title in ("ALL CAPS HEADING", "tHiS iS oDd"):
        keys = _payload_keys(
            page, lambda t=title: page.locator(TITLE_INPUT).first.fill(t)
        )
        assert keys[0] == title


def test_html_like_title_is_sent_as_text(page, base_url):
    _fresh(page, base_url)
    keys = _payload_keys(
        page, lambda: page.locator(TITLE_INPUT).first.fill("<b>Skills</b>")
    )
    assert keys[0] == "<b>Skills</b>"
    assert page.locator(f"{EDITOR_SELECT} b").count() == 0


def test_title_helper_handles_non_string_keys(page, base_url):
    _fresh(page, base_url)
    results = page.evaluate(
        "() => [sectionKeyToTitle(undefined), sectionKeyToTitle(null),"
        " sectionKeyToTitle(42)]"
    )
    assert results == ["", "", "42"]
