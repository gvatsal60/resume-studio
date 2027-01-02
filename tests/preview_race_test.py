"""Only the newest preview may update the iframe (issue #106).

A fake ``fetch`` is installed for ``/api/preview`` so each response's delay
and status can be scripted. The fake body is ``PDF:<cv.name>``, which lets a
test read back which request the iframe is showing.
"""

from __future__ import annotations

from tests.constants_test import (
    CLEAR_STORAGE_SCRIPT,
    EDITOR_SELECT,
    NAME_INPUT,
    TOAST_SELECTOR,
)

ERROR_TOAST = f"{TOAST_SELECTOR}.error"

FAKE_FETCH = """
(() => {
  const realFetch = window.fetch.bind(window);
  window.__previewPlan = null;      // null: use the real server
  window.__previewCalls = [];
  window.fetch = (url, opts = {}) => {
    const plan = window.__previewPlan;
    if (!plan || !String(url).includes('/api/preview')) {
      return realFetch(url, opts);
    }
    const step = plan.shift() || {delay: 0, status: 200};
    const name = JSON.parse(opts.body).cv.name;
    const call = {name, aborted: false, settled: false};
    window.__previewCalls.push(call);
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        call.settled = true;
        const body = step.status === 200
          ? `PDF:${name}`
          : JSON.stringify({errors: [`failed render of ${name}`]});
        resolve(new Response(body, {status: step.status}));
      }, step.delay);
      if (opts.signal) {
        opts.signal.addEventListener('abort', () => {
          call.aborted = true;
          clearTimeout(timer);
          reject(new DOMException('Aborted', 'AbortError'));
        });
      }
    });
  };
})();
"""

SHOWN_SCRIPT = """async () => {
  const src = document.getElementById('preview').src;
  if (!src.startsWith('blob:')) return null;
  return await (await fetch(src)).text();
}"""


def _setup(page, base_url):
    page.add_init_script(FAKE_FETCH)
    page.goto(base_url)
    page.evaluate(CLEAR_STORAGE_SCRIPT)
    page.reload()
    page.wait_for_selector(EDITOR_SELECT)
    page.wait_for_function("() => document.getElementById('preview').src")


def _plan(page, *steps):
    page.evaluate(
        "(steps) => { window.__previewPlan = steps; window.__previewCalls = []; }",
        [{"delay": d, "status": s} for d, s in steps],
    )


def _render_names(page, *names):
    """Start one preview per name, back to back, without waiting."""
    page.evaluate(
        "(names) => names.forEach(n => { state.cv.name = n; updatePreview(); })",
        list(names),
    )


def _shown(page):
    return page.evaluate(SHOWN_SCRIPT)


def _wait_shown(page, expected, timeout_ms=5000):
    for _ in range(timeout_ms // 50):
        if _shown(page) == expected:
            return
        page.wait_for_timeout(50)
    raise AssertionError(f"preview never showed {expected!r}; got {_shown(page)!r}")


def _calls(page):
    return page.evaluate("() => window.__previewCalls")


def _overlay_visible(page):
    return page.evaluate(
        "() => !document.getElementById('preview-empty').classList.contains('hidden')"
    )


# ---------------------------------------------------------------- positive


def test_slow_older_response_does_not_replace_newer_preview(page, base_url):
    _setup(page, base_url)
    _plan(page, (1500, 200), (100, 200))
    _render_names(page, "First", "Second")
    page.wait_for_timeout(2000)
    assert _shown(page) == "PDF:Second"


def test_in_order_responses_show_the_latest(page, base_url):
    _setup(page, base_url)
    _plan(page, (100, 200), (300, 200))
    _render_names(page, "First", "Second")
    page.wait_for_timeout(800)
    assert _shown(page) == "PDF:Second"


def test_sequential_previews_each_update_the_iframe(page, base_url):
    _setup(page, base_url)
    _plan(page, (50, 200), (50, 200))
    _render_names(page, "One")
    _wait_shown(page, "PDF:One")
    _render_names(page, "Two")
    _wait_shown(page, "PDF:Two")
    assert [c["aborted"] for c in _calls(page)] == [False, False]


def test_typing_quickly_ends_on_the_last_value(page, base_url):
    """End to end through the input and the autopreview debounce."""
    _setup(page, base_url)
    _plan(page, (2500, 200), (100, 200))
    page.locator(NAME_INPUT).fill("Typed First")
    page.wait_for_function("() => window.__previewCalls.length === 1")
    page.locator(NAME_INPUT).fill("Typed Second")
    page.wait_for_function("() => window.__previewCalls.length === 2")
    page.wait_for_timeout(3000)
    assert _shown(page) == "PDF:Typed Second"


def test_newer_request_aborts_the_older_one(page, base_url):
    _setup(page, base_url)
    _plan(page, (1500, 200), (100, 200))
    _render_names(page, "First", "Second")
    page.wait_for_timeout(300)
    calls = _calls(page)
    assert calls[0]["aborted"] is True
    assert calls[0]["settled"] is False
    assert calls[1]["aborted"] is False


def test_latest_error_is_still_reported(page, base_url):
    _setup(page, base_url)
    _plan(page, (1000, 200), (100, 422))
    _render_names(page, "First", "Second")
    page.wait_for_timeout(1500)
    assert "failed render of Second" in page.locator(ERROR_TOAST).inner_text()


# ---------------------------------------------------------------- negative


def test_stale_error_is_not_shown_after_newer_success(page, base_url):
    _setup(page, base_url)
    _plan(page, (1000, 422), (100, 200))
    _render_names(page, "First", "Second")
    page.wait_for_timeout(1500)
    assert page.locator(ERROR_TOAST).count() == 0
    assert _shown(page) == "PDF:Second"


def test_stale_success_does_not_replace_preview_after_newer_error(page, base_url):
    _setup(page, base_url)
    _plan(page, (50, 200))
    _render_names(page, "Baseline")
    page.wait_for_timeout(300)
    _plan(page, (1000, 200), (100, 422))
    _render_names(page, "Stale", "Broken")
    page.wait_for_timeout(1500)
    assert _shown(page) == "PDF:Baseline"
    assert "failed render of Broken" in page.locator(ERROR_TOAST).inner_text()


def test_aborted_request_shows_no_abort_error(page, base_url):
    _setup(page, base_url)
    _plan(page, (1000, 200), (100, 200))
    _render_names(page, "First", "Second")
    page.wait_for_timeout(1500)
    assert page.locator(ERROR_TOAST).count() == 0
    assert "abort" not in page.locator(TOAST_SELECTOR).inner_text().lower()


def test_overlay_stays_while_latest_is_pending(page, base_url):
    """A finished older request must not hide the spinner for the newer one."""
    _setup(page, base_url)
    _plan(page, (100, 200), (1500, 200))
    _render_names(page, "First", "Second")
    page.wait_for_timeout(500)
    assert _overlay_visible(page) is True
    assert _shown(page) != "PDF:First"
    page.wait_for_timeout(1500)
    assert _overlay_visible(page) is False
    assert _shown(page) == "PDF:Second"


def test_many_overlapping_requests_keep_only_the_last(page, base_url):
    _setup(page, base_url)
    _plan(page, (900, 200), (700, 200), (500, 200), (300, 200), (100, 200))
    _render_names(page, "N1", "N2", "N3", "N4", "N5")
    page.wait_for_timeout(1500)
    assert _shown(page) == "PDF:N5"
    assert [c["aborted"] for c in _calls(page)] == [True, True, True, True, False]


def test_download_does_not_abort_a_pending_preview(page, base_url):
    _setup(page, base_url)
    _plan(page, (1200, 200))
    _render_names(page, "Preview While Downloading")
    with page.expect_download(timeout=30000) as info:
        page.click("#download-btn")
    assert info.value.suggested_filename.endswith(".pdf")
    page.wait_for_timeout(1500)
    assert _calls(page)[0]["aborted"] is False
    assert _shown(page) == "PDF:Preview While Downloading"
