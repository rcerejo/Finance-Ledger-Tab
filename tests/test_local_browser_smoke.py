"""Opt-in smoke test against the running local Streamlit and disposable API."""
import os
from uuid import uuid4

import pytest


def test_two_browser_sessions_upload_and_ask():
    url = os.getenv("FINANCE_TEST_STREAMLIT_URL")
    if not url:
        pytest.skip("Start Streamlit against a disposable demo database first")
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        try:
            for amount in ("7.35", "41.25"):
                context = browser.new_context()
                page = context.new_page()
                page.goto(url)
                email = f"browser-{uuid4().hex}@example.test"
                page.get_by_label("Email", exact=True).filter(visible=True).fill(email)
                page.get_by_label("Password", exact=True).filter(visible=True).fill("synthetic-browser-password")
                page.get_by_role("button", name="Create account").click()
                page.get_by_text("Account created.", exact=False).wait_for()
                page.get_by_role("tab", name="Log in").click()
                page.get_by_label("Email", exact=True).filter(visible=True).fill(email)
                page.get_by_label("Password", exact=True).filter(visible=True).fill("synthetic-browser-password")
                page.get_by_role("button", name="Log in", exact=True).click()
                page.get_by_role("tab", name="Statements").click()
                page.get_by_label("Statement account name").fill("Synthetic account")
                page.get_by_role("button", name="Add statement account").click()
                page.get_by_text("Statement account added.").wait_for()
                page.get_by_text("Destination account", exact=True).wait_for()
                page.get_by_role("combobox").filter(visible=True).click()
                page.get_by_text("Synthetic account", exact=False).filter(visible=True).last.click()
                page.locator('input[type="file"]').set_input_files({
                    "name": "synthetic.csv", "mimeType": "text/csv",
                    "buffer": f"date,description,amount\n2026-05-02,Synthetic coffee,-{amount}\n".encode(),
                })
                page.get_by_text("synthetic.csv", exact=True).wait_for()
                page.get_by_role("button", name="Import statement", exact=True).click()
                page.get_by_text("Added 1 transactions", exact=False).wait_for()
                page.get_by_role("tab", name="Analyst").click()
                page.get_by_label("Question").fill("What did I spend the most on?")
                page.get_by_role("button", name="Ask", exact=True).click()
                page.get_by_text(f"spending: {amount}", exact=False).wait_for()
                page.get_by_label("New conversation title").fill("Synthetic finance review")
                page.get_by_role("button", name="New conversation").click()
                chat = page.get_by_placeholder("Ask about your finances")
                chat.fill('Find transactions at "Synthetic coffee"')
                chat.press("Enter")
                page.get_by_text(f"USD -{amount}", exact=False).wait_for()
                chat.fill('Set budget "Groceries" USD 125')
                chat.press("Enter")
                page.get_by_role("button", name="Confirm and save").click()
                page.get_by_text("Budgets and goals", exact=True).click()
                page.get_by_text("Budget: Groceries", exact=True).wait_for()
                context.close()
        finally:
            browser.close()
