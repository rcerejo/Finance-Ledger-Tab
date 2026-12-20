"""Opt-in real Chrome smoke test for the Next.js same-origin API integration."""
import os
from datetime import date
from pathlib import Path
from uuid import uuid4

import pytest


def test_next_web_two_users_desktop_and_mobile():
    base = os.getenv("FINANCE_TEST_NEXT_URL")
    if not base:
        pytest.skip("Start the Next.js demo against disposable PostgreSQL first")
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        ids = []
        try:
            for size, merchant in (({"width": 1440, "height": 1000}, "Cedar Market"),
                                   ({"width": 390, "height": 844}, "Elm Market")):
                context = browser.new_context(base_url=base, viewport=size)
                page = context.new_page()
                page.goto("/")
                page.get_by_role("button", name="Create account", exact=True).click()
                page.get_by_label("Email", exact=True).fill(f"next-{uuid4().hex}@example.test")
                page.get_by_label("Password", exact=True).fill("synthetic-test-password-123")
                page.locator("form").get_by_role("button", name="Create account", exact=True).click()
                page.locator("nav").get_by_role("link", name="Transactions", exact=True).filter(visible=True).wait_for()
                assert "finance_session=" not in page.evaluate("document.cookie")
                def navigate(label):
                    page.locator("nav").get_by_role("link", name=label, exact=True).filter(visible=True).click()

                navigate("Accounts")
                page.get_by_label("Account name", exact=True).fill("Synthetic checking")
                page.get_by_role("button", name="Add account", exact=True).click()
                page.get_by_text("Statement account added.", exact=True).wait_for()
                page.get_by_label("Destination account", exact=True).select_option(label="Synthetic checking")
                page.locator('input[type="file"]').set_input_files({
                    "name": "synthetic.csv", "mimeType": "text/csv",
                    "buffer": f"date,description,amount\n{date.today()},{merchant},-21.25\n".encode(),
                })
                page.get_by_role("button", name="Import statement", exact=True).click()
                page.get_by_text("Import complete: 1 added", exact=False).wait_for()
                rows = page.request.get("/api/transactions").json()["transactions"]
                assert len(rows) == 1
                if ids:
                    assert page.request.get(f"/api/transactions/{ids[0]}").status == 404
                ids.append(rows[0]["id"])
                navigate("Planning")
                page.get_by_role("button", name="New plan", exact=True).click()
                editor = page.locator("section").filter(has=page.get_by_role("heading", name="New plan", exact=True))
                editor.get_by_label("Category", exact=True).fill("Groceries")
                editor.get_by_label("Amount", exact=True).fill("100")
                editor.get_by_role("button", name="Save plan", exact=True).click()
                page.get_by_role("heading", name="Groceries", exact=True).wait_for()
                assert page.request.get("/api/analyst/preferences").json()["preferences"][0]["label"] == "Groceries"
                screenshots = os.getenv("FINANCE_TEST_WEB_SCREENSHOTS")
                if screenshots:
                    page.goto("/")
                    page.get_by_role("heading", name="Overview", exact=True).wait_for()
                    page.get_by_text(merchant, exact=True).first.wait_for()
                    page.wait_for_function("""() => [...document.querySelectorAll('.recharts-bar-rectangle path')]
                        .some(bar => bar.getBoundingClientRect().height > 20)""")
                    page.screenshot(path=str(Path(screenshots) / f"ledger-{size['width']}.png"), full_page=True)
                navigate("Transactions")
                page.get_by_text(merchant, exact=True).first.wait_for()
                page.get_by_role("button", name=merchant, exact=True).first.click()
                page.get_by_role("heading", name="Transaction details", exact=True).wait_for()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
                navigate("Analyst")
                page.get_by_label("Ask a question").fill(f'Find transactions at "{merchant}"')
                page.get_by_role("button", name="Send", exact=True).click()
                page.get_by_text("Matching posted transactions", exact=False).wait_for()
                threads = page.request.get("/api/analyst/conversations").json()["conversations"]
                assert len(threads) == 1
                history = page.request.get(f"/api/analyst/conversations/{threads[0]['id']}").json()
                assert history["messages"][0]["result"]["transaction_ids"] == [rows[0]["id"]]
                context.close()
        finally:
            browser.close()
