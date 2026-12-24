"""Test visitor access on Render in fresh signed-out Chromium contexts."""

import os

from playwright.sync_api import sync_playwright

BASE = "https://bicf-staging.onrender.com"
GUIDE = "/install/"


def check_recovery(page):
    """Exercise the signed-out flow without sending mail or changing an account."""
    assert page.goto(BASE + "/review/").status == 200
    page.get_by_role("link", name="Forgot password?").click()
    assert page.url == BASE + "/password-reset/"
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert page.request.post(page.url, data={"email": "check@example.test"}).status == 403
    page.fill('input[name="email"]', "recovery-check@example.test")
    page.locator("form button").click()
    page.wait_for_url(BASE + "/password-reset/sent/")
    assert "recovery-check@example.test" not in page.inner_text("body")
    response = page.goto(BASE + "/password-reset/invalid/invalid/")
    assert "no-store" in response.headers["cache-control"]
    assert "noindex" in response.headers["x-robots-tag"]
    assert page.locator("input[type=password]").count() == 0
    assert page.locator('a[href="/password-reset/"]').is_visible()
    print("Signed-out recovery request and invalid link OK", flush=True)


def check_private_routes(context):
    for path in (
        "/admin/", "/staff/", "/admin/pages/3/view_draft/", "/admin/pages/3/edit/preview/",
        "/admin/pages/3/revisions/1/view/", "/organizer/events/", "/organizer/events/church-weekend/",
        "/organizer/events/church-weekend/export.xlsx", "/organizer/events/church-weekend/export.csv",
        "/admin/signup-sheets/", "/admin/signup-sheets/add/", "/staff/privacy/", "/staff/retention/", "/staff/test-email/",
        "/uploads/original_images/ya-market.webp", "/documents/1/example.pdf", "/media/bicf/ya-market.webp",
    ):
        response = context.request.get(BASE + path, max_redirects=0)
        assert response.status == 302 and response.headers["location"].startswith("/review/?next="), path
    assert context.request.post(BASE + "/tasks/tick/").status == 404
    signup = BASE + "/signup/church-weekend/"
    assert context.request.post(signup, max_redirects=0).status == 403
    for url in (signup + "thanks/", BASE + "/signup/cancel/not-a-token/", BASE + "/signup/offer/not-a-token/"):
        assert context.request.get(url, max_redirects=0).status == 404
    availability = context.request.get(signup + "availability.json").json()
    assert set(availability) == {"event", "open", "canceled", "slots"}
    for slot in availability["slots"]:
        assert set(slot) == {"key", "label", "note", "capacity", "remaining", "full", "waitlist_enabled"}
    print("Private routes, scheduler and signup safeguards OK", flush=True)


def verify(browser, label, options):
    context = browser.new_context(**options)
    assert not context.cookies()
    page = context.new_page()
    page.set_default_timeout(90000)
    errors = []
    page.on("pageerror", lambda exc: errors.append(type(exc).__name__))
    page.on("response", lambda r: errors.append(r.status) if r.status >= 400 else None)
    routes = ["/", GUIDE] if label == "desktop" else [GUIDE, "/"]
    for route in routes:
        response = page.goto(BASE + route)
        assert response.status == 200 and not response.request.redirected_from and page.url == BASE + route
        assert "noindex" in response.headers["x-robots-tag"]
        assert "no-store" in response.headers["cache-control"]
        assert not any(c["name"] == "sessionid" for c in context.cookies())
        page.wait_for_load_state("networkidle")
        assert page.locator("h1").count() == 1
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        if route == GUIDE:
            content = page.locator("main").inner_text()
            assert all(text in content for text in
                       ("Android", "iPhone", "Add to Home Screen", "Safari", "Chrome"))
            if label != "desktop":
                assert page.locator("[data-yours]").get_attribute("data-platform") == label
        else:
            assert page.locator(".x-quad img").count() == 4
            assert page.locator("footer a[href='/install/']").count() == 1
            assert page.evaluate("""Array.from(document.querySelectorAll('.x-quad img'))
                                    .every(i => i.complete && i.naturalWidth > 0)""")
        print(label, route, "OK", flush=True)
    page.wait_for_function("navigator.serviceWorker.controller !== null")
    manifest = context.request.get(BASE + "/static/pwa/site.webmanifest")
    assert manifest.headers["content-type"].startswith("application/manifest+json")
    assert manifest.json()["display"] == "standalone"
    assert manifest.json()["start_url"] == "/app/"
    if label == "android":
        check_recovery(page)
        page.goto(BASE + "/signup/church-weekend/")
        assert page.locator('input[name="email"]').is_visible()
        assert page.locator("#privacy-notice").is_visible()
        checkbox = page.locator('input[name="consent"]')
        assert checkbox.is_visible() and not checkbox.is_checked() and checkbox.evaluate("el => el.required")
        assert page.locator('.signup__privacy a[href="/privacy/"]').is_visible()
        context.set_offline(True)
        page.locator("#offline-warning").wait_for(state="visible")
        page.goto(BASE + "/visit/")
        assert "offline" in page.locator("h1").inner_text().lower()
        assert "Dusíkova" in page.locator("body").inner_text()
        context.set_offline(False)
    if label == "desktop":
        check_private_routes(context)
    cached = page.evaluate("""async () => (await Promise.all((await caches.keys()).map(
        async k => (await (await caches.open(k)).keys()).map(r => new URL(r.url).pathname)
    ))).flat()""")
    assert cached == ["/static/pwa/offline.html"], "Unexpected service worker cache"
    assert not errors, errors
    context.close()


if __name__ == "__main__":
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("BICF_CHROMIUM"))
        verify(browser, "android", pw.devices["Pixel 7"])
        verify(browser, "ios", pw.devices["iPhone 13"])
        verify(browser, "desktop", {"viewport": {"width": 1440, "height": 960}})
        browser.close()

