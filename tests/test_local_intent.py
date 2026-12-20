import json
import os
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from analytics import local_intent


PREFIX = "FINANCE_ANALYST_OLLAMA_"
QUESTION = "How much did I spend at the synthetic grocery store?"


def answer(content='{"tool":"spending"}', **fields):
    return {"done": True, "message": {"role": "assistant", "content": content}, **fields}


class IntentTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {PREFIX + "URL": "http://127.0.0.1:11434"}, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def test_disabled_and_bad_configuration_do_not_connect(self):
        with patch.object(local_intent, "_request") as request:
            del os.environ[PREFIX + "URL"]
            self.assertIsNone(local_intent.plan_intent(QUESTION))
            self.assertEqual(local_intent.health()["status"], "disabled")
            for url in (
                "http://localhost:11434", "http://2130706433", "http://127.1",
                "http://127.000.0.1", "http://127.0.0.1.example.org",
                "http://0.0.0.0", "http://[::ffff:127.0.0.1]", "http://[::2]",
                "https://127.0.0.1", "http://user@127.0.0.1", "http://127.0.0.1:0",
                "http://127.0.0.1:65536", "http://127.0.0.1/api/tags",
                "http://127.0.0.1?", "http://127.0.0.1/#", "http://127.0.0.1\n",
            ):
                with self.subTest(url=url), patch.dict(os.environ, {PREFIX + "URL": url}):
                    self.assertIsNone(local_intent.plan_intent(QUESTION))
                    self.assertEqual(local_intent.health()["status"], "invalid_config")
            for suffix, value in (("TIMEOUT", "inf"), ("TIMEOUT", "31"), ("TIMEOUT", "0"),
                                  ("MODEL", "some-model:120b-cloud"), ("MODEL", "https://invalid")):
                with self.subTest(value=value), patch.dict(os.environ, {
                    PREFIX + "URL": "http://127.0.0.1", PREFIX + suffix: value,
                }):
                    self.assertIsNone(local_intent.plan_intent(QUESTION))
                    self.assertEqual(local_intent.health()["status"], "invalid_config")
            request.assert_not_called()

    def test_only_allowlisted_labels_and_current_question(self):
        tools = ("spending", "cash_flow", "drivers", "cash_compare", "purchases", "unusual",
                 "recurring", "balances", "forecast", "search", "insights", "unknown")
        with patch.dict(os.environ, {
            PREFIX + "URL": "http://[::1]:3210/api/chat",
            PREFIX + "MODEL": "demo:local",
            PREFIX + "TIMEOUT": "1.5",
        }), patch.object(local_intent, "_request") as request:
            for label in tools:
                request.return_value = answer(json.dumps({"tool": label}))
                self.assertEqual(local_intent.plan_intent(QUESTION), label)
            config, path, payload = request.call_args.args
            self.assertEqual((config.host, config.port, config.model, config.timeout),
                             ("::1", 3210, "demo:local", 1.5))
            self.assertEqual(path, "/api/chat")
            self.assertEqual(payload["messages"][1:], [{"role": "user", "content": QUESTION}])
            self.assertEqual(payload["messages"][0]["role"], "system")
            self.assertEqual(set(payload["format"]["properties"]["tool"]["enum"]), set(tools))
            self.assertFalse(payload["format"]["additionalProperties"])
            self.assertFalse(payload["stream"])
            self.assertNotIn("tools", payload)

    def test_invalid_questions_and_outputs_fail_closed(self):
        with patch.object(local_intent, "_request") as request:
            for question in (" ", "", "x" * 5000):
                self.assertIsNone(local_intent.plan_intent(question))
            request.assert_not_called()
            for content in (
                'spending', 'null', '[]', '{}', '{"tool":42}', '{"tool":[]}', '{"tool":"Spending"}',
                '{"tool":"sql"}', '{"tool":"search","params":{"query":"anything"}}',
                '{"tool":"spending","tool":"spending"}', '{"tool":NaN}', 'x' * 2000,
                '```json\n{"tool":"spending"}\n```', '{"tool":"spending"} {}',
            ):
                with self.subTest(content=content[:80]):
                    request.return_value = answer(content)
                    self.assertIsNone(local_intent.plan_intent(QUESTION))
            for response in (
                [], {"done": True}, {**answer(), "done": 1}, answer(done_reason="length"),
                answer(error="server error"), answer(None),
                {**answer(), "message": {"role": "user", "content": '{"tool":"spending"}'}},
                {"done": True, "message": {**answer()["message"], "tool_calls": [{"name": "sql"}]}},
            ):
                request.return_value = response
                self.assertIsNone(local_intent.plan_intent(QUESTION))

    def test_health_checks_model_listing_without_chat(self):
        with patch.dict(os.environ, {PREFIX + "MODEL": "demo"}), patch.object(local_intent, "_request") as request:
            request.return_value = {"models": [{"model": "demo:latest"}]}
            self.assertEqual(local_intent.health(), {"enabled": True, "ready": True, "status": "ready"})
            self.assertEqual(request.call_args.args[1:], ("/api/tags",))
            request.return_value = {"models": [{"name": "some-other-model"}]}
            self.assertEqual(local_intent.health()["status"], "model_missing")
            request.return_value = {"error": "do not expose details"}
            self.assertEqual(local_intent.health()["status"], "unavailable")

    def test_http_ignores_proxy_refuses_redirects_and_bounds_responses(self):
        behavior = {"status": 200, "body": json.dumps(answer()).encode(), "delay": 0}
        calls = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                calls.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                time.sleep(behavior["delay"])
                try:
                    self.send_response(behavior["status"])
                    if behavior["status"] == 307:
                        self.send_header("Location", "/redirected")
                    self.end_headers()  # No Content-Length: the reader must enforce its own cap.
                    self.wfile.write(behavior["body"])
                except OSError:
                    pass

            def log_message(self, *args):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with patch.dict(os.environ, {
                    PREFIX + "URL": f"http://127.0.0.1:{server.server_port}",
                    "HTTP_PROXY": "http://127.0.0.1:1", "ALL_PROXY": "http://127.0.0.1:1",
                }):
                    self.assertEqual(local_intent.plan_intent(QUESTION), "spending")
                    self.assertEqual(calls[0][1]["messages"][-1]["content"], QUESTION)
                    behavior["status"] = 307
                    self.assertIsNone(local_intent.plan_intent(QUESTION))
                    self.assertEqual([path for path, _ in calls], ["/api/chat", "/api/chat"])
                    behavior.update(status=200, body=b"x" * (local_intent._MAX_RESPONSE + 1))
                    self.assertIsNone(local_intent.plan_intent(QUESTION))
                    behavior["body"] = b'{"done":true,"done":true}'
                    self.assertIsNone(local_intent.plan_intent(QUESTION))
                    behavior.update(body=json.dumps(answer()).encode(), delay=0.3)
                    with patch.dict(os.environ, {PREFIX + "TIMEOUT": "0.05"}):
                        self.assertIsNone(local_intent.plan_intent(QUESTION))
            finally:
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    unittest.main()
