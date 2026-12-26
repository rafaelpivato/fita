"""Run on an empty disposable Compose stack after smoke_composition in CI."""
import os
import re
import secrets
import shutil

from playwright.sync_api import expect, sync_playwright

ROOT = "http://127.0.0.1:18080/"


def review(page, width, height):
    page.set_viewport_size({"width": width, "height": height})
    page.goto(ROOT)
    page.get_by_role("link", name=re.compile("Two colors")).click()
    expect(page).to_have_url(re.compile("/versions/2$"))
    expect(page.locator("video")).to_have_count(1)
    expect(page.locator("video")).to_have_attribute("src", re.compile("export.mp4$"))
    page.get_by_text("Background music · 1").click()
    expect(page.get_by_text("Music · silence.wav")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.locator(".history-row").filter(has_text="v1").click()
    expect(page).to_have_url(re.compile("/versions/1$"))
    page.reload()
    expect(page.locator("video")).to_have_attribute("src", re.compile("preview.mp4$"))
    page.wait_for_function("document.querySelector('video')?.readyState >= 1")
    page.get_by_role("button", name=re.compile("^Clip 2,")).click()
    page.wait_for_function("Math.abs(document.querySelector('video').currentTime - 0.75) < .05")
    expect(page.locator(".inspect-sequence [aria-current]")).to_have_text("2")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    with page.expect_download() as response:
        page.get_by_role("link", name="Download final MP4").click()
    assert response.value.path().stat().st_size > 0
    page.get_by_role("link", name="Activity", exact=True).click()
    page.get_by_role("link", name=re.compile("Two colors · Review v1")).first.click()
    expect(page).to_have_url(re.compile("/versions/1$"))
    page.get_by_role("link", name="Projects", exact=True).click()
    page.get_by_role("link", name=re.compile("Originals")).click()
    expect(page.get_by_text("red.mp4", exact=True)).to_be_visible()
    page.get_by_role("link", name="Settings", exact=True).click()
    expect(page.get_by_role("heading", name="Diagnostics")).to_be_visible()
    page.get_by_role("link", name="Library", exact=True).click()
    expect(page.get_by_role("heading", name="Music library")).to_be_visible()
    print(f"PASS {width} × {height} • review, seek, download, activity, originals and navigation")


if __name__ == "__main__":
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise SystemExit("This setup creates a test account in the disposable CI stack only.")
    with sync_playwright() as runner:
        browser = runner.chromium.launch(executable_path=shutil.which("google-chrome"))
        page = browser.new_page()
        errors = []
        writes = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.goto(ROOT)
        password = secrets.token_urlsafe(24)
        page.locator("#username").fill("review-test")
        page.locator("#password").fill(password)
        page.locator("#confirmation").fill(password)
        page.get_by_role("button", name="Create workspace").click()
        expect(page.locator(".card").first).to_be_visible(timeout=15000)
        page.on("request", lambda r: writes.append(r.url) if r.method == "POST" else None)
        for viewport in ((390, 844), (1366, 768)):
            review(page, *viewport)
        assert not errors, errors
        assert not writes, writes
        # Project language is a separate editable preference. Verify the
        # save, reload, and reset flow on the disposable test project.
        page.set_viewport_size({"width": 390, "height": 844})
        page.get_by_role("link", name="Projects", exact=True).click()
        page.get_by_role("link", name="Manage", exact=True).click()
        language = page.get_by_role("combobox", name="Project transcription language", exact=True)
        expect(language).to_have_value("auto")
        language.select_option("pt")
        page.get_by_role("button", name="Save language", exact=True).click()
        expect(page.get_by_text("Project language saved.", exact=True)).to_be_visible()
        page.reload()
        expect(language).to_have_value("pt")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        language.select_option("auto")
        page.get_by_role("button", name="Save language", exact=True).click()
        expect(page.get_by_text("Project language saved.", exact=True)).to_be_visible()
        page.reload()
        expect(language).to_have_value("auto")
        assert not errors, errors
        print("PASS Project language preference persists and resets")
        browser.close()
