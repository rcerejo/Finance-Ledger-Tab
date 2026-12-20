"""Opt-in Chrome tests with synthetic API responses for the analyst and planning screens."""
import os

import pytest


@pytest.fixture
def feature_page():
    base = os.getenv("FINANCE_TEST_NEXT_URL")
    if not base:
        pytest.skip("Start the local Next.js application first")
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        page = browser.new_page(base_url=base, viewport={"width": 390, "height": 844})
        page.route("**/auth/me", lambda route: route.fulfill(json={"user_id": "synthetic"}))
        page.route("**/api/connections", lambda route: route.fulfill(json={"connections": []}))
        yield page
        browser.close()


def test_analyst_prefills_without_sending_and_confirms_explicitly(feature_page):
    page = feature_page
    thread = {"id": "demo", "title": "Set a dining budget", "messages": []}
    actions = []
    proposal = {"id": "proposal", "kind": "budget", "label": "Dining", "currency": "USD", "amount": "100"}

    def respond(route):
        suffix = route.request.url.split("/api/analyst/conversations", 1)[1]
        method = route.request.method
        if not suffix and method == "GET":
            route.fulfill(json={"conversations": [{"id": thread["id"], "title": thread["title"]}] if actions else []})
        elif not suffix and method == "POST":
            actions.append("create")
            route.fulfill(json=thread)
        elif suffix == "/demo/turns":
            actions.append("turn")
            question = route.request.post_data_json["question"]
            result = {"answer": "Proposed dining budget.", "transaction_ids": ["test#tx"], "proposal": proposal}
            thread["messages"].append({"question": question, "result": result})
            route.fulfill(json=result)
        elif suffix == "/demo/proposals/proposal/confirm":
            actions.append("confirm")
            proposal["status"] = "confirmed"
            route.fulfill(json={"confirmed": True})
        else:
            route.fulfill(json=thread)

    page.route("**/api/analyst/conversations**", respond)
    page.goto("/analyst?q=Set+a+dining+budget")
    playwright = pytest.importorskip("playwright.sync_api")
    playwright.expect(page.get_by_label("Ask a question")).to_have_value("Set a dining budget")
    assert actions == []
    page.get_by_role("button", name="Send", exact=True).click()
    confirm = page.get_by_role("button", name="Confirm and save")
    confirm.wait_for()
    assert actions == ["create", "turn"]
    page.get_by_text("Evidence (1)", exact=True).click()
    assert page.get_by_role("link", name="test#tx").get_attribute("href") == "/transactions?id=test%23tx"
    confirm.click()
    page.get_by_text("Proposal saved.", exact=True).wait_for()
    assert actions == ["create", "turn", "confirm"]
    assert confirm.count() == 0
    page.reload()
    page.get_by_role("navigation", name="Conversation history").get_by_role(
        "button", name="Set a dining budget").click()
    page.get_by_text("Proposed dining budget.", exact=False).wait_for()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


def test_planning_replaces_same_identity_and_calculates_without_saving(feature_page):
    page = feature_page
    writes = []
    item = {"id": "plan", "kind": "goal", "label": "Emergency fund", "amount": "500", "currency": "CAD"}

    def preferences(route):
        if route.request.method == "POST":
            change = route.request.post_data_json
            writes.append(change)
            item.update(change)
            route.fulfill(json=item)
        else:
            route.fulfill(json={"preferences": [item]})

    def scenario(route):
        assert route.request.post_data_json == {"category": "Dining", "currency": "USD", "percent": "-25"}
        route.fulfill(json={"baseline": "100", "adjusted": "75", "change": "-25", "currency": "USD",
                            "transaction_ids": ["evidence"]})

    page.route("**/api/analyst/preferences", preferences)
    page.route("**/api/analyst/scenarios", scenario)
    page.goto("/planning")
    page.get_by_role("button", name="Edit Emergency fund").click()
    page.get_by_label("Amount", exact=True).fill("650")
    page.get_by_label("Target date (optional)").fill("2027-12-31")
    assert writes == []
    page.get_by_role("button", name="Save plan").click()
    page.get_by_text("Plan saved.", exact=True).wait_for()
    assert writes == [{"kind": "goal", "label": "Emergency fund", "currency": "CAD",
                       "amount": "650", "target_date": "2027-12-31"}]
    page.get_by_label("Category", exact=True).fill("Dining")
    page.get_by_label("Percentage change").fill("-25")
    page.get_by_role("button", name="Calculate scenario").click()
    page.get_by_text("$75.00", exact=True).wait_for()
    assert len(writes) == 1
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
