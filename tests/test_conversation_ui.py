from datetime import date

from streamlit.testing.v1 import AppTest


def _app():
    return AppTest.from_string('''
import streamlit as st

from app.api_client import APIError
from app.conversation_ui import render_conversations

if "fake_rows" not in st.session_state:
    st.session_state.fake_rows = {}
    st.session_state.fake_calls = []


class FakeClient:
    def list_conversations(self):
        return [{"id": key, "title": row["title"]} for key, row in st.session_state.fake_rows.items()]

    def create_conversation(self, title):
        key = f"synthetic-{len(st.session_state.fake_rows) + 1}"
        st.session_state.fake_rows[key] = {"id": key, "title": title, "messages": []}
        return {"id": key}

    def get_conversation(self, conversation_id):
        return st.session_state.fake_rows[conversation_id]

    def delete_conversation(self, conversation_id):
        del st.session_state.fake_rows[conversation_id]

    def send_turn(self, conversation_id, question, start_date=None, end_date=None):
        st.session_state.fake_calls.append(("send", conversation_id, question, start_date, end_date))
        if question == "fail":
            raise APIError("private raw error")
        result = {
            "answer": "<script>synthetic answer</script>",
            "transaction_ids": ["synthetic-evidence"],
            "goal_progress": {"label": "Bike", "currency": "USD", "saved": "20.00", "target": "100.00"},
        }
        st.session_state.fake_rows[conversation_id]["messages"].append({"question": question, "result": result})
        return result

    def list_preferences(self):
        return [{"kind": "budget", "label": "Groceries", "currency": "USD",
                 "amount": "300.00", "progress": {"spent": "83.20"}}]

    def confirm_proposal(self, conversation_id, proposal_id):
        st.session_state.fake_calls.append(("confirm", conversation_id, proposal_id))
        for message in st.session_state.fake_rows[conversation_id]["messages"]:
            proposal = message["result"].get("proposal", {})
            if proposal.get("id") == proposal_id:
                proposal["status"] = "confirmed"


render_conversations(FakeClient())
''', default_timeout=15).run()


def _button(app, label):
    return next(button for button in app.button if button.label == label)


def _create(app, title):
    app.text_input[0].set_value(title)
    _button(app, "New conversation").click().run()
    assert not app.exception


def _text(app):
    return [node.value for node in app.text]


def test_list_create_switch_resume_and_delete():
    app = _app()
    assert app.info[0].value == "No conversations yet."
    _create(app, "<b>First</b>")
    assert "<b>First</b>" in _text(app)
    app.chat_input[0].set_value("First question").run()
    _create(app, "Second")
    assert app.selectbox[0].value == "synthetic-2"
    assert "First question" not in _text(app)
    app.selectbox[0].select("synthetic-1").run()
    assert "First question" in _text(app)
    _button(app, "Delete conversation").click().run()
    assert not app.exception
    assert app.selectbox[0].value == "synthetic-2"
    assert "First question" not in _text(app)


def test_suggestion_dates_plain_text_evidence_and_progress():
    app = _app()
    _create(app, "Analysis")
    start, end = date(2026, 3, 1), date(2026, 3, 31)
    prompt = "Why did my spending change last month?"
    app.date_input[0].set_value(end)
    app.date_input[1].set_value(start)
    _button(app, prompt).click().run()
    assert app.warning
    assert not app.session_state.fake_calls
    app.date_input[0].set_value(start)
    app.date_input[1].set_value(end)
    _button(app, prompt).click().run()
    assert not app.exception
    assert app.session_state.fake_calls == [("send", "synthetic-1", prompt, start, end)]
    assert "<script>synthetic answer</script>" in _text(app)
    assert "synthetic-evidence" in _text(app)
    assert "Spent: USD 83.20" in _text(app)
    assert "Saved: USD 20.00" in _text(app)
    assert "Target: USD 100.00" in _text(app)
    app.run()
    assert _text(app).count(prompt) == 1


def test_chat_text_never_confirms_a_proposal():
    app = _app()
    _create(app, "Budget")
    app.session_state.fake_rows["synthetic-1"]["messages"].append({
        "question": "Propose a budget",
        "result": {"answer": "Review the proposal.", "transaction_ids": [], "proposal": {
            "id": "synthetic-proposal", "kind": "budget", "label": "<b>Groceries</b>",
            "currency": "USD", "amount": "300.00",
        }},
    })
    app.run()
    assert "<b>Groceries</b>: USD 300.00" in _text(app)
    app.chat_input[0].set_value("Confirm and save").run()
    assert app.session_state.fake_calls == [("send", "synthetic-1", "Confirm and save", None, None)]
    _button(app, "Confirm and save").click().run()
    assert not app.exception
    assert app.session_state.fake_calls[-1] == ("confirm", "synthetic-1", "synthetic-proposal")
    # Refresh the rendered tree after the confirmation-triggered rerun.
    app.run()
    assert not any(button.label == "Confirm and save" for button in app.button)
    assert len(app.session_state.fake_calls) == 2


def test_api_errors_do_not_display_raw_details():
    app = _app()
    _create(app, "Errors")
    app.chat_input[0].set_value("fail").run()
    assert not app.exception
    assert "could not be answered" in app.error[0].value
    assert "private raw error" not in app.error[0].value
