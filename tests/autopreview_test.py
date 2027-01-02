"""Every control honours Auto Preview; removals refresh and persist.

- #110: changing the theme rendered even with Auto Preview off.
- #124: removing a section, entry, highlight or social network didn't
  refresh the preview.
- #125: removing a highlight wasn't saved, so it came back after reload.
"""

from __future__ import annotations

import pytest

from tests.constants_test import (
    AUTOPREVIEW_CHECKBOX,
    CLEAR_STORAGE_SCRIPT,
    EDITOR_SELECT,
    NAME_INPUT,
    SECTION_ADD_BUTTON,
    SECTION_ADD_SELECT,
    THEME_SELECT,
    TITLE_INPUT,
)

PREVIEW_READY = (
    "() => (document.getElementById('preview').src || '').startsWith('blob:')"
)
HIGHLIGHTS = "textarea[placeholder='Achievement or responsibility']"
SOCIAL_NETWORKS = "input[placeholder='LinkedIn']"
ENTRY_HEADS = ".entry-head"
QUIET_MS = 1500  # longer than the 700 ms autopreview debounce


def _fresh(page, base_url, autopreview=True):
    page.goto(base_url)
    page.evaluate(CLEAR_STORAGE_SCRIPT)
    page.reload()
    page.wait_for_selector(EDITOR_SELECT)
    page.wait_for_function(PREVIEW_READY, timeout=20000)
    page.wait_for_timeout(900)  # let any initial debounce settle
    if not autopreview:
        page.uncheck(AUTOPREVIEW_CHECKBOX)


def _previews_during(page, action, wait_ms=QUIET_MS):
    sent = []

    def on_request(request):
        if "/api/preview" in request.url:
            sent.append(request)

    page.on("request", on_request)
    action()
    page.wait_for_timeout(wait_ms)
    page.remove_listener("request", on_request)
    return sent


def _other_theme(page):
    current = page.locator(THEME_SELECT).input_value()
    options = page.eval_on_selector_all(
        f"{THEME_SELECT} option", "os => os.map(o => o.value)"
    )
    return next(o for o in options if o != current)


def _remove_social(page):
    row = page.locator(SOCIAL_NETWORKS).first.locator("xpath=../..")
    row.locator("button").first.click()


def _remove_section(page):
    page.locator(".card-remove").first.click()


def _remove_entry(page):
    page.locator(".entry-remove").first.click()


def _remove_highlight(page):
    page.locator(".list-item button").first.click()


REMOVALS = {
    "social network": (_remove_social, SOCIAL_NETWORKS),
    "section": (_remove_section, TITLE_INPUT),
    "entry": (_remove_entry, ENTRY_HEADS),
    "highlight": (_remove_highlight, HIGHLIGHTS),
}


# ----------------------------------------------------- Auto Preview on


def test_theme_change_renders_immediately(page, base_url):
    _fresh(page, base_url)
    theme = _other_theme(page)
    sent = _previews_during(
        page, lambda: page.select_option(THEME_SELECT, theme), wait_ms=400
    )
    assert len(sent) == 1
    assert sent[0].post_data_json["design"]["theme"] == theme


@pytest.mark.parametrize("what", list(REMOVALS))
def test_removal_refreshes_preview(page, base_url, what):
    remove, selector = REMOVALS[what]
    _fresh(page, base_url)
    before = page.locator(selector).count()
    sent = _previews_during(page, lambda: remove(page))
    assert page.locator(selector).count() == before - 1
    assert len(sent) == 1, f"removing a {what} sent {len(sent)} previews"


def test_removed_section_is_missing_from_payload(page, base_url):
    _fresh(page, base_url)
    first = page.locator(TITLE_INPUT).first.input_value()
    sent = _previews_during(page, lambda: _remove_section(page))
    assert first not in sent[-1].post_data_json["cv"]["sections"]


def test_removed_social_network_is_missing_from_payload(page, base_url):
    _fresh(page, base_url)
    first = page.locator(SOCIAL_NETWORKS).first.input_value()
    sent = _previews_during(page, lambda: _remove_social(page))
    networks = sent[-1].post_data_json["cv"]["social_networks"]
    assert first not in [n["network"] for n in networks]


@pytest.mark.parametrize("what", list(REMOVALS))
def test_removal_survives_reload(page, base_url, what):
    remove, selector = REMOVALS[what]
    _fresh(page, base_url)
    before = page.locator(selector).count()
    remove(page)
    page.reload()
    page.wait_for_selector(EDITOR_SELECT)
    page.wait_for_function(PREVIEW_READY, timeout=20000)
    assert page.locator(selector).count() == before - 1


def test_turning_autopreview_back_on_renders_pending_edits(page, base_url):
    _fresh(page, base_url, autopreview=False)
    page.locator(NAME_INPUT).fill("Edited While Off")
    page.wait_for_timeout(QUIET_MS)
    sent = _previews_during(page, lambda: page.check(AUTOPREVIEW_CHECKBOX))
    assert len(sent) == 1
    assert sent[0].post_data_json["cv"]["name"] == "Edited While Off"


# ---------------------------------------------------- Auto Preview off


def test_theme_change_does_not_render_when_off(page, base_url):
    _fresh(page, base_url, autopreview=False)
    theme = _other_theme(page)
    sent = _previews_during(page, lambda: page.select_option(THEME_SELECT, theme))
    assert sent == []


def test_manual_preview_uses_theme_chosen_while_off(page, base_url):
    _fresh(page, base_url, autopreview=False)
    theme = _other_theme(page)
    page.select_option(THEME_SELECT, theme)
    sent = _previews_during(page, lambda: page.click("#preview-btn"))
    assert len(sent) == 1
    assert sent[0].post_data_json["design"]["theme"] == theme


@pytest.mark.parametrize("what", list(REMOVALS))
def test_removal_does_not_render_when_off(page, base_url, what):
    remove, _ = REMOVALS[what]
    _fresh(page, base_url, autopreview=False)
    assert _previews_during(page, lambda: remove(page)) == []


@pytest.mark.parametrize(
    "action",
    [
        lambda p: p.locator(NAME_INPUT).fill("Nobody"),
        lambda p: p.locator(HIGHLIGHTS).first.fill("changed"),
        lambda p: p.select_option("#page-size", "a5"),
        lambda p: p.check("#show-footer"),
        lambda p: p.locator("#margin-top").fill("1cm"),
        lambda p: p.evaluate(
            "() => { const c = document.getElementById('accent-color');"
            " c.value = '#ff0000'; c.dispatchEvent(new Event('input')); }"
        ),
        lambda p: p.locator("button[title='Move down']").first.click(),
        lambda p: p.locator(".format-toolbar--global [data-action='bold']").click(),
        lambda p: (
            p.select_option(SECTION_ADD_SELECT, "custom"),
            p.locator(SECTION_ADD_BUTTON).click(),
        ),
    ],
    ids=[
        "name",
        "highlight",
        "page-size",
        "footer",
        "margin",
        "accent",
        "move",
        "bold",
        "add-section",
    ],
)
def test_no_control_renders_when_off(page, base_url, action):
    _fresh(page, base_url, autopreview=False)
    page.locator(HIGHLIGHTS).first.focus()
    assert _previews_during(page, lambda: action(page)) == []


def test_turning_autopreview_off_does_not_render(page, base_url):
    _fresh(page, base_url)
    assert _previews_during(page, lambda: page.uncheck(AUTOPREVIEW_CHECKBOX)) == []


def test_autopreview_off_survives_reload_and_theme_still_quiet(page, base_url):
    _fresh(page, base_url, autopreview=False)
    page.reload()
    page.wait_for_selector(EDITOR_SELECT)
    page.wait_for_function(PREVIEW_READY, timeout=20000)
    page.wait_for_timeout(900)
    assert not page.is_checked(AUTOPREVIEW_CHECKBOX)
    theme = _other_theme(page)
    sent = _previews_during(page, lambda: page.select_option(THEME_SELECT, theme))
    assert sent == []


def test_download_still_works_when_off(page, base_url):
    _fresh(page, base_url, autopreview=False)
    with page.expect_download(timeout=30000) as info:
        page.click("#download-btn")
    assert info.value.suggested_filename.endswith(".pdf")
