from datetime import date

from streamlit.testing.v1 import AppTest


def test_renderer_uses_injected_get_and_preserves_decimal_text_and_evidence():
    app = AppTest.from_string('''
from app.multi_user_analytics import render_analytics

def call(path):
    if path.startswith("/api/analytics/largest-purchases"):
        return {"purchases": [{"currency": "USD", "spending": "0.0100", "merchant": path,
                               "transaction_ids": ["synthetic-evidence"]}]}
    if path == "/api/analytics/cash-flow":
        return {"months": []}
    raise AssertionError(path)

render_analytics(call)
''').run()
    assert not app.exception
    assert "No matching insights" in app.info[0].value
    app.selectbox[0].select("Largest purchases")
    app.date_input[0].set_value(date(2026, 3, 1))
    app.run()
    assert not app.exception
    row = app.dataframe[0].value.iloc[0]
    assert row["spending"] == "0.0100"
    assert row["merchant"] == "/api/analytics/largest-purchases?start_date=2026-03-01"
    assert "synthetic-evidence" in app.json[0].value
