"""Section titles must be non-empty and unique (issue #105).

Sections are sent to RenderCV as an object keyed by title, so a duplicate or
empty title used to drop a section from the PDF without any warning.
"""

from __future__ import annotations

import json

from tests.constants_test import (
    CLEAR_STORAGE_SCRIPT,
    EDITOR_SELECT,
    SECTION_ADD_BUTTON,
    SECTION_ADD_SELECT,
    TITLE_INPUT,
    TOAST_SELECTOR,
)

PREVIEW_READY = (
    "() => (document.getElementById('preview').src || '').startsWith('blob:')"
)
ERROR_TOAST = f"{TOAST_SELECTOR}.error"
REMOVE_SECTION = ".card:has(button[title='Move down']) .card-remove"


def _fresh(page, base_url):
    page.goto(base_url)
    page.evaluate(CLEAR_STORAGE_SCRIPT)
    page.reload()
    page.wait_for_selector(EDITOR_SELECT)
    page.wait_for_function(PREVIEW_READY, timeout=20000)


def _titles(page):
    return page.locator(TITLE_INPUT)


def _record_requests(page, path):
    sent = []
    page.on("request", lambda r: path in r.url and sent.append(r))
    return sent


def _invalid_flags(page):
    return page.eval_on_selector_all(
        TITLE_INPUT, "els => els.map(e => e.getAttribute('aria-invalid'))"
    )


def _preview_sections(page, action):
    with page.expect_response(lambda r: "/api/preview" in r.url) as info:
        action()
    assert info.value.status == 200, info.value.text()
    return info.value.request.post_data_json["cv"]["sections"]


# ---------------------------------------------------------------- positive


def test_unique_titles_render_every_section(page, base_url):
    _fresh(page, base_url)
    count = _titles(page).count()
    sections = _preview_sections(page, lambda: page.click("#preview-btn"))
    assert len(sections) == count
    assert all(flag == "false" for flag in _invalid_flags(page))
    assert page.locator(ERROR_TOAST).count() == 0


def test_fixing_a_duplicate_clears_the_error_and_renders(page, base_url):
    _fresh(page, base_url)
    first = _titles(page).nth(0).input_value()
    _titles(page).nth(1).fill(first)
    assert _invalid_flags(page)[:2] == ["true", "true"]
    sections = _preview_sections(
        page, lambda: _titles(page).nth(1).fill("Technical Skills")
    )
    assert "Technical Skills" in sections
    assert len(sections) == _titles(page).count()
    assert all(flag == "false" for flag in _invalid_flags(page))


def test_removing_one_duplicate_clears_the_error(page, base_url):
    _fresh(page, base_url)
    first = _titles(page).nth(0).input_value()
    _titles(page).nth(1).fill(first)
    page.locator(REMOVE_SECTION).nth(1).click()
    assert all(flag == "false" for flag in _invalid_flags(page))
    sections = _preview_sections(page, lambda: page.click("#preview-btn"))
    assert len(sections) == _titles(page).count()


def test_similar_but_different_titles_are_allowed(page, base_url):
    _fresh(page, base_url)
    _titles(page).nth(0).fill("Projects 2024")
    _titles(page).nth(1).fill("Projects 2023")
    sections = _preview_sections(page, lambda: page.click("#preview-btn"))
    assert len(sections) == _titles(page).count()


def test_adding_a_section_type_that_exists_gets_a_unique_title(page, base_url):
    _fresh(page, base_url)
    titles = [t.input_value() for t in _titles(page).all()]
    assert "Projects" in titles
    for _ in range(2):
        page.select_option(SECTION_ADD_SELECT, "projects")
        page.locator(SECTION_ADD_BUTTON).click()
    titles = [t.input_value() for t in _titles(page).all()]
    assert titles[-2:] == ["Projects 2", "Projects 3"]
    sections = _preview_sections(page, lambda: page.click("#preview-btn"))
    assert len(sections) == len(titles)


# ---------------------------------------------------------------- negative


def test_duplicate_title_blocks_preview_and_explains_why(page, base_url):
    _fresh(page, base_url)
    sent = _record_requests(page, "/api/preview")
    first = _titles(page).nth(0).input_value()
    _titles(page).nth(1).fill(first)
    page.wait_for_timeout(1500)
    assert sent == []
    toast = page.locator(ERROR_TOAST)
    assert toast.count() == 1
    assert f'"{first}" is used more than once' in toast.inner_text()
    assert _invalid_flags(page)[:2] == ["true", "true"]
    assert all(flag == "false" for flag in _invalid_flags(page)[2:])


def test_duplicate_ignores_case_and_surrounding_spaces(page, base_url):
    _fresh(page, base_url)
    sent = _record_requests(page, "/api/preview")
    first = _titles(page).nth(0).input_value()
    _titles(page).nth(1).fill(f"  {first.upper()}  ")
    page.click("#preview-btn")
    page.wait_for_timeout(500)
    assert sent == []
    assert _invalid_flags(page)[:2] == ["true", "true"]
    assert "used more than once" in page.locator(ERROR_TOAST).inner_text()


def test_three_identical_titles_flag_all_and_report_once(page, base_url):
    _fresh(page, base_url)
    first = _titles(page).nth(0).input_value()
    _titles(page).nth(1).fill(first)
    _titles(page).nth(2).fill(first)
    page.click("#preview-btn")
    assert _invalid_flags(page)[:3] == ["true", "true", "true"]
    text = page.locator(ERROR_TOAST).inner_text()
    assert text.count("used more than once") == 1


def test_empty_title_blocks_preview(page, base_url):
    _fresh(page, base_url)
    sent = _record_requests(page, "/api/preview")
    _titles(page).nth(2).fill("")
    page.click("#preview-btn")
    page.wait_for_timeout(500)
    assert sent == []
    assert "Section 3 needs a title." in page.locator(ERROR_TOAST).inner_text()
    assert _invalid_flags(page)[2] == "true"


def test_whitespace_only_title_counts_as_empty(page, base_url):
    _fresh(page, base_url)
    sent = _record_requests(page, "/api/preview")
    _titles(page).nth(0).fill("   ")
    page.click("#preview-btn")
    page.wait_for_timeout(500)
    assert sent == []
    assert "Section 1 needs a title." in page.locator(ERROR_TOAST).inner_text()


def test_two_empty_titles_are_reported_separately(page, base_url):
    _fresh(page, base_url)
    _titles(page).nth(0).fill("")
    _titles(page).nth(1).fill("")
    page.click("#preview-btn")
    text = page.locator(ERROR_TOAST).inner_text()
    assert "Section 1 needs a title." in text
    assert "Section 2 needs a title." in text
    assert "used more than once" not in text


def test_duplicate_title_blocks_download(page, base_url):
    _fresh(page, base_url)
    sent = _record_requests(page, "/api/render")
    first = _titles(page).nth(0).input_value()
    _titles(page).nth(1).fill(first)
    page.click("#download-btn")
    page.wait_for_timeout(1000)
    assert sent == []
    assert "used more than once" in page.locator(ERROR_TOAST).inner_text()


def test_newly_added_section_with_existing_title_is_flagged(page, base_url):
    _fresh(page, base_url)
    page.select_option(SECTION_ADD_SELECT, "custom")
    page.locator(SECTION_ADD_BUTTON).click()
    first = _titles(page).nth(0).input_value()
    _titles(page).last.fill(first)
    flags = _invalid_flags(page)
    assert flags[0] == "true"
    assert flags[-1] == "true"


def test_saved_state_with_duplicates_is_flagged_on_load(page, base_url):
    """A resume saved before this check existed must not render silently."""
    _fresh(page, base_url)
    saved = page.evaluate(
        "() => { saveState(); return JSON.parse(localStorage.getItem('rendercv_state')); }"
    )
    saved["cv"]["sections"][1]["title"] = saved["cv"]["sections"][0]["title"]
    page.evaluate("(s) => localStorage.setItem('rendercv_state', s)", json.dumps(saved))
    sent = _record_requests(page, "/api/preview")
    page.reload()
    page.wait_for_selector(TITLE_INPUT)
    page.wait_for_timeout(1000)
    assert sent == []
    assert _invalid_flags(page)[:2] == ["true", "true"]
    assert "used more than once" in page.locator(ERROR_TOAST).inner_text()
