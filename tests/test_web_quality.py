"""Opt-in Chrome audit of the live local workspace at three widths."""
import json
import os
from time import perf_counter
from uuid import uuid4

import pytest


def test_web_quality():
    base = os.getenv("FINANCE_TEST_NEXT_URL")
    if not base:
        pytest.skip("Local Next.js test URL required")
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        measurements = []
        for width in (375, 768, 1440):
            with browser.new_context(base_url=base, viewport={"width": width, "height": 900}) as context:
                registered = context.request.post("/auth/register", data={
                    "email": f"quality-{uuid4().hex}@example.test",
                    "password": "synthetic-test-password-123",
                })
                assert registered.ok
                page = context.new_page()
                for route, heading in [("/", "Overview"), ("/transactions", "Transactions"),
                                       ("/analyst", "Financial analyst"), ("/planning", "Planning"),
                                       ("/accounts", "Accounts"), ("/settings", "Settings")]:
                    urls = []
                    page.on("request", lambda req: urls.append(req.url))
                    start = perf_counter()
                    page.goto(route)
                    page.get_by_role("heading", name=heading, exact=True).wait_for()
                    page.wait_for_load_state("networkidle")
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), (width, route)
                    assert page.get_by_role("main").count() == 1
                    assert page.locator("h1").count() == 1
                    assert page.locator('nav [aria-current="page"]').filter(visible=True).count() == 1
                    if route == "/":
                        page.keyboard.press("Tab")
                        assert page.evaluate("document.activeElement.textContent.trim()") == "Skip to content"
                        measurements.append({"width": width, "overview_ms_including_idle": round((perf_counter()-start)*1000),
                                             "api_requests": sum("/api/" in url for url in urls)})
        browser.close()
    print(json.dumps(measurements))
