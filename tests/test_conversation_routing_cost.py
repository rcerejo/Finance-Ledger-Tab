import unittest
from datetime import date
from unittest.mock import patch

from analytics.conversation import run_turn
from analytics.read_only import AnalyticsWindow


class ConversationRoutingCostTests(unittest.TestCase):
    def check_dispatch(self, original, suggested, expected):
        window = AnalyticsWindow(None, None)
        today = date(2026, 1, 15)
        service, scope = object(), object()
        reply = {"answer": "Synthetic answer", "transaction_ids": []}
        with (
            patch("analytics.conversation._route", return_value={"intent": original}) as route,
            patch("analytics.local_intent.plan_intent", return_value=suggested) as plan,
            patch("analytics.conversation.ask", return_value=reply) as ask,
        ):
            self.assertEqual(
                run_turn(service, scope, "Synthetic question", window, {}, today=today),
                (reply, {}),
            )
            route.assert_called_once_with({"question": "Synthetic question"})
            self.assertEqual(plan.call_count, int(original == "unknown"))
            ask.assert_called_once_with(service, scope, expected, window, today=today)

    def test_known_intent_skips_optional_planner(self):
        self.check_dispatch("spending", None, "Synthetic question")

    def test_fallback_preserves_alias_dispatch(self):
        self.check_dispatch("unknown", "spending", "Show my spending")

    def test_unknown_without_fallback_preserves_question(self):
        self.check_dispatch("unknown", None, "Synthetic question")
