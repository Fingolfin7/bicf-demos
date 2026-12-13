"""Check both gated Render links in fresh Chromium contexts without sending forms to the church."""

import os
from getpass import getpass

from playwright.sync_api import sync_playwright

BASE = "https://bicf-staging.onrender.com"
GUIDE = "/install/"


def verify(browser, label, options, password):
    context = browser.new_context(**options)
    page = context.new_page()
    page.set_default_timeout(90000)
    errors = []
    page.on("pageerror", lambda exc: errors.append(type(exc).__name__))
    page.on("response", lambda r: errors.append(r.status) if r.status >= 400 else None)
    routes = ["/", GUIDE] if label == "desktop" else [GUIDE, "/"]
    page.goto(BASE + routes[0])
    assert page.url.startswith(BASE + "/review/?next=")
    page.fill("#id_username", "reviewer")
    page.fill("#id_password", password)
    page.get_by_role("button", name="Sign in").click()
    page.wait_for_url(BASE + routes[0])
    for route in routes:
        if page.url != BASE + route:
            page.goto(BASE + route)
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
    assert manifest.json()["start_url"] == "/"
    if label == "android":
        page.goto(BASE + "/signup/church-weekend/")
        context.set_offline(True)
        page.locator("#offline-warning").wait_for(state="visible")
        page.goto(BASE + "/visit/")
        assert "offline" in page.locator("h1").inner_text().lower()
        assert "Dusíkova" in page.locator("body").inner_text()
        context.set_offline(False)
    cached = page.evaluate("""async () => (await Promise.all((await caches.keys()).map(
        async k => (await (await caches.open(k)).keys()).map(r => new URL(r.url).pathname)
    ))).flat()""")
    assert cached == ["/static/pwa/offline.html"], "Unexpected service worker cache"
    assert not errors, errors
    context.close()


if __name__ == "__main__":
    password = os.getenv("BICF_LOGIN") or getpass("Staging reviewer password: ")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("BICF_CHROMIUM"))
        verify(browser, "android", pw.devices["Pixel 7"], password)
        verify(browser, "ios", pw.devices["iPhone 13"], password)
        verify(browser, "desktop", {"viewport": {"width": 1440, "height": 960}}, password)
        browser.close()

