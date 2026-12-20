from pathlib import Path
import unittest

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


COMPONENT = Path(__file__).resolve().parents[1] / "app/plaid_link_component/index.html"
PARENT = """
<script>
const messages = [];
const frame = () => document.querySelector("iframe");
function render(token, environment = "sandbox") {
  frame().contentWindow.postMessage({
    type: "streamlit:render", args: {token, environment},
    dfs: [], disabled: false, theme: {}
  }, "*");
}
window.addEventListener("message", event => {
  if (event.source !== frame().contentWindow || !event.data.isStreamlitMessage) return;
  messages.push(event.data);
  if (event.data.type === "streamlit:componentReady") render("sandbox-link-one");
});
</script>
<iframe src="/component"></iframe>
"""
MOCK_SDK = """
window.opens = [];
window.Plaid = { create(options) {
  return { open: () => window.opens.push(options) };
}};
"""


@unittest.skipUnless(sync_playwright, "Optional browser test requires Playwright and Chrome")
class PlaidLinkBrowserTests(unittest.TestCase):
    def test_streamlit_message_round_trip_with_mock_sdk(self):
        def mock_network(route):
            url = route.request.url
            if url == "http://streamlit.test/":
                return route.fulfill(content_type="text/html", body=PARENT)
            if url == "http://streamlit.test/component":
                return route.fulfill(content_type="text/html", body=COMPONENT.read_text(encoding="utf-8"))
            if url == "https://cdn.plaid.com/link/v2/stable/link-initialize.js":
                return route.fulfill(content_type="application/javascript", body=MOCK_SDK)
            return route.abort()

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="chrome")
            try:
                page = browser.new_page()
                page.route("**/*", mock_network)
                page.goto("http://streamlit.test/")
                frame = page.frame(url="http://streamlit.test/component")
                frame.wait_for_function("window.opens?.length === 1")
                page.evaluate("render('sandbox-link-one')")
                frame.evaluate("""() => {
                  opens[0].onSuccess("synthetic-public", { institution: {
                    institution_id: "ins_synthetic", name: "Mock Bank"
                  }});
                  opens[0].onExit(null);
                }""")
                page.wait_for_function("messages.some(m => m.type === 'streamlit:setComponentValue')")
                self.assertEqual(page.evaluate("messages[0].apiVersion"), 1)
                self.assertTrue(page.evaluate("messages.some(m => m.type === 'streamlit:setFrameHeight')"))
                result = page.evaluate("messages.find(m => m.type === 'streamlit:setComponentValue')")
                self.assertEqual(result["dataType"], "json")
                self.assertEqual(result["value"], {
                    "type": "success", "public_token": "synthetic-public",
                    "institution_id": "ins_synthetic", "institution_name": "Mock Bank",
                })
                page.evaluate("render('not-sandbox', 'production')")
                page.evaluate("render('sandbox-link-two')")
                frame.wait_for_function("window.opens?.length === 2")
                self.assertEqual(frame.evaluate("opens.map(x => x.token)"), [
                    "sandbox-link-one", "sandbox-link-two",
                ])
                frame.evaluate("opens[1].onExit(null)")
                page.wait_for_function("messages.some(m => m.value?.type === 'cancel')")
                self.assertEqual(page.evaluate("messages.filter(m => m.value).length"), 2)
            finally:
                browser.close()
