"""Small session-aware client for the multi-user Finance Ledger API."""
from __future__ import annotations

import http.cookiejar
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import date
from typing import Any, Mapping


class APIError(RuntimeError):
    """Safe API failure suitable for display in the UI."""


@dataclass
class FinanceAPIClient:
    base_url: str = "http://127.0.0.1:8000"
    timeout: float = 15

    def __post_init__(self) -> None:
        self.base_url = self.base_url.rstrip("/")
        self._cookies = http.cookiejar.CookieJar()
        self._opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self._cookies))

    def _request(self, method: str, path: str, payload: Mapping[str, Any] | None = None) -> Any:
        data = json.dumps(dict(payload)).encode("utf-8") if payload is not None else None
        headers = {"Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        csrf = next((c.value for c in self._cookies if c.name == "finance_csrf"), None)
        if csrf:
            headers["X-CSRF-Token"] = csrf
        request = urllib.request.Request(self.base_url + path, data=data, headers=headers, method=method)
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            # Never surface raw provider/server details, which can contain sensitive data.
            safe_code = None
            try:
                body = json.loads(exc.read().decode("utf-8"))
                detail = body.get("detail") if isinstance(body, dict) else None
                code = detail.get("code") if isinstance(detail, dict) else None
                if isinstance(code, str) and re.fullmatch(r"[A-Z0-9_]{1,80}", code):
                    safe_code = code
            except (ValueError, UnicodeDecodeError):
                pass
            suffix = f" ({safe_code})" if safe_code else ""
            raise APIError(f"Request failed (HTTP {exc.code}){suffix}. Check and try again.") from None
        except (OSError, TimeoutError, urllib.error.URLError):
            raise APIError("The Finance Ledger service is unavailable. Try again shortly.") from None
        if not raw:
            return {}
        try:
            result = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise APIError("The Finance Ledger service returned an invalid response.") from None
        if not isinstance(result, (dict, list)):
            raise APIError("The Finance Ledger service returned an invalid response.")
        return result

    def register(self, email: str, password: str) -> dict[str, Any]:
        return self._request("POST", "/auth/register", {"email": email, "password": password})

    def login(self, email: str, password: str) -> dict[str, Any]:
        return self._request("POST", "/auth/login", {"email": email, "password": password})

    def logout(self) -> dict[str, Any]:
        return self._request("POST", "/auth/logout", {})

    def me(self) -> dict[str, Any]:
        return self._request("GET", "/auth/me")

    def connections(self) -> list[dict[str, Any]]:
        result = self._request("GET", "/api/connections")
        return self._envelope_list(result, "connections")

    @staticmethod
    def _envelope_list(result: Any, key: str) -> list[dict[str, Any]]:
        if not isinstance(result, dict) or not isinstance(result.get(key), list):
            raise APIError("The Finance Ledger service returned an invalid response.")
        if any(not isinstance(item, dict) for item in result[key]):
            raise APIError("The Finance Ledger service returned an invalid response.")
        return result[key]

    def link_token(self) -> dict[str, Any]:
        return self._request("POST", "/api/connections/link-token", {})

    def exchange(self, public_token: str, institution_id: str | None = None,
                 institution_name: str | None = None) -> dict[str, Any]:
        return self._request("POST", "/api/connections/exchange", {
            "public_token": public_token, "institution_id": institution_id,
            "institution_name": institution_name or "Financial institution",
        })

    def update_link_token(self, connection_id: str) -> dict[str, Any]:
        return self._request("POST", f"/api/connections/{urllib.parse.quote(connection_id, safe='')}/update-link-token", {})

    def complete_update(self, connection_id: str) -> dict[str, Any]:
        return self._request("POST", f"/api/connections/{urllib.parse.quote(connection_id, safe='')}/update-complete", {})

    def refresh_accounts(self, connection_id: str) -> dict[str, Any]:
        return self._request("POST", f"/api/connections/{urllib.parse.quote(connection_id, safe='')}/accounts/refresh", {})

    def accounts(self) -> list[dict[str, Any]]:
        result = self._request("GET", "/api/accounts")
        return self._envelope_list(result, "accounts")

    def create_statement_account(self, name: str, currency: str) -> dict[str, Any]:
        return self._request("POST", "/api/accounts/statement", {"name": name, "currency": currency})

    def get_analytics(self, path: str) -> dict[str, Any]:
        if not path.startswith("/api/analytics/"):
            raise ValueError("Unsupported analytics endpoint")
        return self._request("GET", path)

    def ask_analyst(self, question: str, start_date: date | None, end_date: date | None) -> dict[str, Any]:
        return self._request("POST", "/api/analyst/ask", {
            "question": question, "start_date": start_date.isoformat() if start_date else None,
            "end_date": end_date.isoformat() if end_date else None,
        })

    def list_conversations(self):
        return self._envelope_list(self._request("GET", "/api/analyst/conversations"), "conversations")

    def create_conversation(self, title):
        return self._request("POST", "/api/analyst/conversations", {"title": title})

    @staticmethod
    def _conversation_path(identifier):
        return "/api/analyst/conversations/" + urllib.parse.quote(str(identifier), safe="")

    def get_conversation(self, identifier):
        return self._request("GET", self._conversation_path(identifier))

    def delete_conversation(self, identifier):
        return self._request("DELETE", self._conversation_path(identifier))

    def send_turn(self, identifier, question, start_date=None, end_date=None):
        return self._request("POST", self._conversation_path(identifier) + "/turns", {
            "question": question, "start_date": start_date.isoformat() if start_date else None,
            "end_date": end_date.isoformat() if end_date else None,
        })

    def confirm_proposal(self, identifier, proposal_id):
        suffix = "/proposals/" + urllib.parse.quote(str(proposal_id), safe="") + "/confirm"
        return self._request("POST", self._conversation_path(identifier) + suffix, {})

    def list_preferences(self):
        return self._envelope_list(self._request("GET", "/api/analyst/preferences"), "preferences")

    def transactions(self, *, start_date: date | None = None, end_date: date | None = None,
                     account_id: str | None = None, category: str | None = None,
                     include_pending: bool = True, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
        query = urllib.parse.urlencode({k: v for k, v in {
            "start_date": start_date.isoformat() if start_date else None,
            "end_date": end_date.isoformat() if end_date else None,
            "account_id": account_id, "category": category,
            "include_pending": str(include_pending).lower(), "limit": limit, "offset": offset,
        }.items() if v is not None})
        result = self._request("GET", "/api/transactions?" + query)
        return self._envelope_list(result, "transactions")

    def sync(self, connection_id: str) -> dict[str, Any]:
        return self._request("POST", f"/api/connections/{urllib.parse.quote(connection_id, safe='')}/sync", {})

    def disconnect(self, connection_id: str) -> dict[str, Any]:
        return self._request("DELETE", f"/api/connections/{urllib.parse.quote(connection_id, safe='')}")
