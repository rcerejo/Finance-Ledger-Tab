"""Browser contract checks using synthetic, intercepted API responses."""
import json
import os
from urllib.parse import parse_qs, urlsplit

import pytest


def test_account_upload_sandbox_link_and_transaction_explorer():
    base = os.getenv("FINANCE_TEST_NEXT_URL")
    if not base:
        pytest.skip("Start the local Next.js frontend and set FINANCE_TEST_NEXT_URL")
    playwright = pytest.importorskip("playwright.sync_api")
    account = {"id": "account-test", "display_name": "Test checking", "connection_id": None, "currency": "USD"}
    connection = {"id": "connection-test", "institution_name": "Sandbox Bank", "status": "connected"}
    transaction_id = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
    transaction = {
        "id": transaction_id, "account_id": account["id"], "description": "Synthetic market purchase",
        "merchant_name": "Market", "category": "Groceries", "amount": "-12.34", "currency": "USD",
        "pending": True, "transaction_date": "2026-07-05", "source_references": ["statement:test:1"],
    }
    mutations = []
    transaction_queries = []
    csv = "date,description,amount\n2026-07-05,Market,-12.34\n"
    sync = {"status": "succeeded", "added": 1, "modified": 0, "removed": 0}

    def mock_api(route):
        request = route.request
        url = urlsplit(request.url)
        path = url.path
        if request.method != "GET":
            mutations.append((path, request.post_data, request.headers))
        if path == "/auth/me":
            result = {"user_id": "user-test"}
        elif path == "/api/accounts":
            result = {"accounts": [account]}
        elif path == "/api/connections":
            result = {"connections": [connection]}
        elif path == "/api/accounts/account-test/statements":
            result = {"statement": {"status": "imported", "created": 1, "matched": 0}}
        elif path.endswith("/link-token") or path.endswith("/update-link-token"):
            result = {"link_token": "link-sandbox-synthetic"}
        elif path.endswith("/exchange"):
            result = {"connection": {"connection_id": connection["id"]}}
        elif path.endswith("/sync"):
            result = sync
        elif path.endswith("/update-complete"):
            result = {"sync": sync}
        elif path == "/api/transactions":
            params = parse_qs(url.query)
            transaction_queries.append(params)
            result = {"transactions": [transaction]}
        elif path == f"/api/transactions/{transaction_id}":
            result = {"transaction": transaction}
        else:
            result = {}
        route.fulfill(json=result)

    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        try:
            context = browser.new_context(base_url=base, viewport={"width": 390, "height": 844})
            context.add_cookies([{"name": "finance_csrf", "value": "synthetic-csrf", "url": base}])
            page = context.new_page()
            page.route("**/auth/me", mock_api)
            page.route("**/api/**", mock_api)
            sdk_hits = []

            def mock_sdk(route):
                sdk_hits.append(route.request.url)
                route.fulfill(content_type="application/javascript", body="""
                    window.Plaid = {create: (options) => ({
                        open: () => options.onSuccess("public-sandbox-synthetic",
                            {institution: {institution_id: "ins_test", name: "Sandbox Bank"}}),
                        destroy: () => {},
                    })};
                """)

            page.route("https://cdn.plaid.com/link/v2/stable/link-initialize.js", mock_sdk)
            page.goto("/accounts")
            page.get_by_label("Destination account").select_option(account["id"])
            assert sdk_hits == []
            page.get_by_label("Statement file", exact=False).set_input_files({
                "name": "synthetic.csv", "mimeType": "application/octet-stream", "buffer": csv.encode(),
            })
            page.get_by_role("button", name="Import statement").click()
            page.get_by_text("Import complete: 1 added, 0 matched existing transactions.").wait_for()
            assert mutations[0][1] == csv
            assert mutations[0][2]["content-type"] == "text/csv"
            assert mutations[0][2]["x-csrf-token"] == "synthetic-csrf"
            page.get_by_role("button", name="Connect test bank").click()
            page.get_by_text("Sync complete: 1 added, 0 updated, 0 removed.").wait_for()
            exchange = [body for path, body, _ in mutations if path.endswith("/exchange")]
            assert len(exchange) == 1
            assert json.loads(exchange[0])["public_token"] == "public-sandbox-synthetic"
            assert len(sdk_hits) == 1
            with page.expect_response("**/api/connections/connection-test/update-complete"):
                page.get_by_role("button", name="Reconnect", exact=True).click()
            assert len([path for path, _, _ in mutations if path.endswith("/exchange")]) == 1
            assert all("access_token" not in (body or "") for _, body, _ in mutations)

            page.goto("/transactions")
            page.get_by_label("Search", exact=True).fill("Market & Co")
            page.get_by_label("Status", exact=True).select_option("pending")
            page.get_by_label("Sort by", exact=True).select_option("amount")
            with page.expect_response(lambda response: "q=Market" in response.url):
                page.get_by_role("button", name="Apply filters").click()
            assert transaction_queries[-1]["q"] == ["Market & Co"]
            assert transaction_queries[-1]["status"] == ["pending"]
            assert transaction_queries[-1]["sort"] == ["amount"]
            page.get_by_role("button", name="Market", exact=True).click()
            page.get_by_text("statement:test:1").wait_for()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
            with page.expect_response(f"**/api/transactions/{transaction_id}"):
                page.goto(f"/transactions?id={transaction_id}")
            page.get_by_role("heading", name="Transaction details").wait_for()
            page.get_by_text("statement:test:1").wait_for()
        finally:
            browser.close()
