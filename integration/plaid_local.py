from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import sys
import threading
import uuid
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from ingestion.statement_parser import init_db


KEYRING_SERVICE = "FinanceLedgerLab.Plaid"
MAX_REQUEST_BYTES = 16 * 1024
PLAID_LINK_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Connect a bank | Finance Ledger Lab</title>
  <script src="https://cdn.plaid.com/link/v2/stable/link-initialize.js"></script>
  <style>
    body { font: 16px system-ui, sans-serif; margin: 3rem auto; max-width: 42rem; padding: 0 1rem; color: #17211d; }
    button { padding: .7rem 1rem; font: inherit; cursor: pointer; }
    #status { margin-top: 1.25rem; white-space: pre-wrap; }
  </style>
</head>
<body>
  <h1>Connect your bank</h1>
  <p>Bank sign-in and permission approval happen in Plaid Link. Finance Ledger Lab does not receive your bank password.</p>
  <button id="connect" type="button">Choose institution</button>
  <p id="status" role="status" aria-live="polite"></p>
  <script>
    const statusNode = document.getElementById("status");
    const button = document.getElementById("connect");
    const setStatus = (message) => { statusNode.textContent = message; };
    button.addEventListener("click", async () => {
      button.disabled = true;
      setStatus("Preparing a secure connection...");
      try {
        const response = await fetch("/api/link-token", { method: "POST" });
        const result = await response.json();
        if (!response.ok) throw new Error(result.message || "Could not start Plaid Link.");
        const handler = Plaid.create({
          token: result.link_token,
          onSuccess: async (publicToken, metadata) => {
            setStatus("Saving the connection and importing available transactions...");
            try {
              const exchange = await fetch("/api/exchange", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                  public_token: publicToken,
                  institution_id: metadata.institution?.institution_id || "",
                  institution_name: metadata.institution?.name || "Financial institution"
                })
              });
              const saved = await exchange.json();
              if (!exchange.ok) throw new Error(saved.message || "Could not save this connection.");
              setStatus(saved.message);
            } catch (error) {
              setStatus(error.message || "The connection could not be saved.");
            } finally {
              button.disabled = false;
            }
          },
          onExit: (error) => {
            if (error) setStatus("Plaid Link ended before connecting. You can try again.");
            button.disabled = false;
          }
        });
        handler.open();
        setStatus("Complete the approval steps in Plaid Link.");
      } catch (error) {
        setStatus(error.message || "Could not start Plaid Link.");
        button.disabled = false;
      }
    });
  </script>
</body>
</html>"""


class PlaidAPIError(RuntimeError):
    def __init__(self, code: str, message: str = "") -> None:
        self.code = code or "PLAID_REQUEST_FAILED"
        self.message = message
        super().__init__(self.code)


class TokenStore(Protocol):
    def ensure_secure(self) -> None: ...

    def get(self, item_id: str) -> str | None: ...

    def set(self, item_id: str, access_token: str) -> None: ...

    def delete(self, item_id: str) -> None: ...


class OSKeyringTokenStore:
    """Keep Plaid access tokens in the operating system credential store."""

    def _keyring(self):
        try:
            import keyring
        except ImportError as exc:
            raise RuntimeError("Install the keyring dependency before using Plaid.") from exc
        backend = keyring.get_keyring()
        if getattr(backend, "priority", 0) <= 0.5:
            raise RuntimeError(
                "No secure OS credential store is available; Plaid tokens will not be saved in plaintext."
            )
        return keyring

    def ensure_secure(self) -> None:
        self._keyring()

    def get(self, item_id: str) -> str | None:
        return self._keyring().get_password(KEYRING_SERVICE, item_id)

    def set(self, item_id: str, access_token: str) -> None:
        self._keyring().set_password(KEYRING_SERVICE, item_id, access_token)

    def delete(self, item_id: str) -> None:
        keyring = self._keyring()
        try:
            keyring.delete_password(KEYRING_SERVICE, item_id)
        except keyring.errors.PasswordDeleteError:
            pass


@dataclass(frozen=True)
class PlaidConfig:
    client_id: str
    secret: str
    environment: str
    db_path: Path
    host: str = "127.0.0.1"
    port: int = 8765
    redirect_uri: str = ""

    @classmethod
    def from_env(cls) -> PlaidConfig:
        environment = os.environ.get("PLAID_ENV", "sandbox").strip().lower()
        if environment != "sandbox":
            raise ValueError("Only Plaid Sandbox is enabled; production configuration is disabled.")
        port = int(os.environ.get("PLAID_LOCAL_PORT", "8765"))
        if not 1024 <= port <= 65535:
            raise ValueError("PLAID_LOCAL_PORT must be between 1024 and 65535.")
        return cls(
            client_id=os.environ.get("PLAID_CLIENT_ID", "").strip(),
            secret=os.environ.get("PLAID_SECRET", "").strip(),
            environment=environment,
            db_path=Path(os.environ.get("FINANCE_DB_PATH", "outputs/finance_raw.sqlite")).expanduser(),
            port=port,
            redirect_uri=os.environ.get("PLAID_REDIRECT_URI", "").strip(),
        )

    @property
    def api_base(self) -> str:
        return f"https://{self.environment}.plaid.com"

    @property
    def configured(self) -> bool:
        return bool(self.client_id and self.secret)


def plaid_request(config: PlaidConfig, path: str, payload: dict[str, Any]) -> dict[str, Any]:
    if not config.configured:
        raise RuntimeError("Set PLAID_CLIENT_ID and PLAID_SECRET in this terminal first.")
    body = {**payload, "client_id": config.client_id, "secret": config.secret}
    request = Request(
        f"{config.api_base}{path}",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=30) as response:
            result = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        try:
            error = json.loads(exc.read().decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            error = {}
        raise PlaidAPIError(
            str(error.get("error_code") or "PLAID_REQUEST_FAILED"),
            str(error.get("display_message") or error.get("error_message") or ""),
        ) from None
    except (URLError, TimeoutError, OSError) as exc:
        raise RuntimeError("Could not reach Plaid. Check the network and try again.") from exc
    if not isinstance(result, dict):
        raise RuntimeError("Plaid returned an unexpected response.")
    return result


def normalized_plaid_amount(value: Any) -> float:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("Plaid returned a transaction with an invalid amount.") from exc
    if not amount.is_finite():
        raise ValueError("Plaid returned a transaction with an invalid amount.")
    # Plaid signs outflows positive; this project stores spending as negative.
    return float(-amount)


def _stable_id(prefix: str, value: str) -> str:
    return f"{prefix}_{hashlib.sha256(value.encode('utf-8')).hexdigest()[:32]}"


class PlaidLocalService:
    def __init__(
        self,
        config: PlaidConfig,
        token_store: TokenStore | None = None,
        api_call=plaid_request,
    ) -> None:
        self.config = config
        self.token_store = token_store or OSKeyringTokenStore()
        self.api_call = api_call
        self._operation_lock = threading.Lock()
        self.ensure_schema()

    def ensure_schema(self) -> None:
        connection = init_db(self.config.db_path)
        connection.close()
        with closing(sqlite3.connect(self.config.db_path)) as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS plaid_connections (
                    item_id TEXT PRIMARY KEY,
                    institution_id TEXT,
                    institution_name TEXT NOT NULL,
                    file_id TEXT NOT NULL UNIQUE,
                    transaction_cursor TEXT,
                    sync_status TEXT NOT NULL,
                    connected_at TEXT NOT NULL,
                    last_sync_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_plaid_connections_institution
                    ON plaid_connections(institution_name);
                """
            )
            connection.commit()

    def create_link_token(self) -> str:
        if not self.config.configured:
            raise RuntimeError("Set PLAID_CLIENT_ID and PLAID_SECRET in this terminal first.")
        payload: dict[str, Any] = {
            "client_name": "Finance Ledger Lab",
            "language": "en",
            "country_codes": ["US"],
            "user": {"client_user_id": "finance-ledger-local-user"},
            "products": ["transactions"],
        }
        if self.config.redirect_uri:
            payload["redirect_uri"] = self.config.redirect_uri
        response = self.api_call(self.config, "/link/token/create", payload)
        link_token = response.get("link_token")
        if not isinstance(link_token, str) or not link_token:
            raise RuntimeError("Plaid did not return a Link token.")
        return link_token

    def connect(self, public_token: str, institution_id: str, institution_name: str) -> dict[str, Any]:
        if not public_token or len(public_token) > 4096:
            raise ValueError("Plaid did not provide a valid temporary connection token.")
        self.token_store.ensure_secure()
        with self._operation_lock:
            exchanged = self.api_call(
                self.config,
                "/item/public_token/exchange",
                {"public_token": public_token},
            )
            item_id = str(exchanged.get("item_id", ""))
            access_token = exchanged.get("access_token")
            if not item_id or not isinstance(access_token, str) or not access_token:
                raise RuntimeError("Plaid did not return a usable connection.")
            safe_name = institution_name.strip()[:120] or "Financial institution"
            file_id = _stable_id("plaid", item_id)[:24]
            file_hash = hashlib.sha256(f"plaid-item:{item_id}".encode("utf-8")).hexdigest()
            connected_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
            self.token_store.set(item_id, access_token)
            try:
                with closing(sqlite3.connect(self.config.db_path)) as connection:
                    connection.execute("PRAGMA foreign_keys = ON")
                    with connection:
                        connection.execute(
                            """
                            INSERT INTO raw_statement_files (
                                file_id, original_filename, source_file_path, file_hash, bank_name,
                                account_id, statement_period_start, statement_period_end, parser_name,
                                parser_version, parse_status, row_count, validation_status,
                                validation_message, created_at
                            ) VALUES (?, ?, ?, ?, ?, ?, '', '', 'plaid', '1', 'connected', 0,
                                      'passed', 'Connected via Plaid Link', ?)
                            ON CONFLICT(file_hash) DO UPDATE SET bank_name = excluded.bank_name
                            """,
                            (
                                file_id,
                                f"Plaid connection: {safe_name}",
                                "Plaid connected account",
                                file_hash,
                                safe_name,
                                "plaid_item",
                                connected_at,
                            ),
                        )
                        connection.execute(
                            """
                            INSERT INTO plaid_connections (
                                item_id, institution_id, institution_name, file_id, transaction_cursor,
                                sync_status, connected_at, last_sync_at
                            ) VALUES (?, ?, ?, ?, NULL, 'connected', ?, NULL)
                            ON CONFLICT(item_id) DO UPDATE SET
                                institution_id = excluded.institution_id,
                                institution_name = excluded.institution_name,
                                sync_status = 'connected'
                            """,
                            (item_id, institution_id[:120], safe_name, file_id, connected_at),
                        )
            except Exception:
                self.token_store.delete(item_id)
                try:
                    self.api_call(
                        self.config,
                        "/item/remove",
                        {"access_token": access_token},
                    )
                except Exception:
                    pass
                raise

        result = self.sync_item(item_id)
        result["item_id"] = item_id
        return result

    def _connection(self, item_id: str) -> tuple[str, str, str | None]:
        with closing(sqlite3.connect(self.config.db_path)) as connection:
            row = connection.execute(
                "SELECT institution_name, file_id, transaction_cursor "
                "FROM plaid_connections WHERE item_id = ?",
                (item_id,),
            ).fetchone()
        if not row:
            raise ValueError("That Plaid connection is not in the local database.")
        return str(row[0]), str(row[1]), row[2]

    def sync_item(self, item_id: str) -> dict[str, Any]:
        self.ensure_schema()
        with self._operation_lock:
            institution_name, file_id, saved_cursor = self._connection(item_id)
            access_token = self.token_store.get(item_id)
            if not access_token:
                raise RuntimeError(
                    "This connection token is missing from the OS credential store. "
                    "Disconnect it and connect again."
                )

            try:
                added, modified, removed, next_cursor = self._fetch_updates(access_token, saved_cursor)
            except PlaidAPIError as exc:
                if exc.code == "PRODUCT_NOT_READY":
                    self._set_sync_status(item_id, "waiting_for_transactions")
                    return {
                        "item_id": item_id,
                        "institution_name": institution_name,
                        "status": "waiting_for_transactions",
                        "added": 0,
                        "modified": 0,
                        "removed": 0,
                        "message": "The connection is saved. Plaid is still preparing transaction history; try Sync again shortly.",
                    }
                self._set_sync_status(item_id, "sync_error")
                raise

            synced_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
            with closing(sqlite3.connect(self.config.db_path)) as connection:
                connection.execute("PRAGMA foreign_keys = ON")
                with connection:
                    for transaction in added + modified:
                        self._upsert_transaction(
                            connection,
                            item_id,
                            file_id,
                            institution_name,
                            transaction,
                            synced_at,
                        )
                    for transaction in removed:
                        raw_id = str(transaction.get("transaction_id", ""))
                        if raw_id:
                            connection.execute(
                                "DELETE FROM raw_transactions WHERE transaction_id = ?",
                                (_stable_id("plaidtx", f"{item_id}|{raw_id}"),),
                            )
                    row_count = connection.execute(
                        "SELECT count(*) FROM raw_transactions WHERE file_id = ?", (file_id,)
                    ).fetchone()[0]
                    connection.execute(
                        """
                        UPDATE raw_statement_files
                        SET row_count = ?, parse_status = 'synced', validation_status = 'passed',
                            validation_message = 'Synchronized from Plaid Transactions'
                        WHERE file_id = ?
                        """,
                        (int(row_count), file_id),
                    )
                    connection.execute(
                        """
                        UPDATE plaid_connections
                        SET transaction_cursor = ?, sync_status = 'synced', last_sync_at = ?
                        WHERE item_id = ?
                        """,
                        (next_cursor, synced_at, item_id),
                    )

            return {
                "item_id": item_id,
                "institution_name": institution_name,
                "status": "synced",
                "added": len(added),
                "modified": len(modified),
                "removed": len(removed),
                "message": "Transaction sync completed.",
            }

    def _fetch_updates(
        self,
        access_token: str,
        saved_cursor: str | None,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], str]:
        start_cursor = saved_cursor or ""
        for attempt in range(2):
            cursor = start_cursor
            added: list[dict[str, Any]] = []
            modified: list[dict[str, Any]] = []
            removed: list[dict[str, Any]] = []
            try:
                while True:
                    response = self.api_call(
                        self.config,
                        "/transactions/sync",
                        {"access_token": access_token, "cursor": cursor},
                    )
                    added.extend(response.get("added") or [])
                    modified.extend(response.get("modified") or [])
                    removed.extend(response.get("removed") or [])
                    next_cursor = response.get("next_cursor")
                    if not isinstance(next_cursor, str) or not next_cursor:
                        raise RuntimeError("Plaid did not return a transaction sync cursor.")
                    cursor = next_cursor
                    if not response.get("has_more", False):
                        return added, modified, removed, cursor
            except PlaidAPIError as exc:
                if exc.code == "TRANSACTIONS_SYNC_MUTATION_DURING_PAGINATION" and attempt == 0:
                    continue
                raise
        raise RuntimeError("Plaid transaction data changed repeatedly during sync; retry later.")

    def _upsert_transaction(
        self,
        connection: sqlite3.Connection,
        item_id: str,
        file_id: str,
        institution_name: str,
        transaction: dict[str, Any],
        synced_at: str,
    ) -> None:
        plaid_id = str(transaction.get("transaction_id", ""))
        account_raw = str(transaction.get("account_id", ""))
        if not plaid_id or not account_raw:
            raise ValueError("Plaid returned a transaction without required identifiers.")
        raw_amount = transaction.get("amount")
        amount = normalized_plaid_amount(raw_amount)
        posted_date = str(transaction.get("date") or "")
        authorized_date = str(transaction.get("authorized_date") or "")
        transaction_date = authorized_date or posted_date
        description = str(
            transaction.get("original_description")
            or transaction.get("name")
            or "Plaid transaction"
        )[:500]
        merchant = str(transaction.get("merchant_name") or transaction.get("name") or description)[:300]
        transaction_id = _stable_id("plaidtx", f"{item_id}|{plaid_id}")
        account_id = _stable_id("plaidacct", f"{item_id}|{account_raw}")
        source_file = f"Plaid: {institution_name}"
        audit_fields = {
            "transaction_id": plaid_id,
            "amount": raw_amount,
            "date": posted_date,
            "authorized_date": authorized_date or None,
            "name": str(transaction.get("name") or "")[:300],
            "original_description": description,
            "merchant_name": merchant,
            "iso_currency_code": transaction.get("iso_currency_code"),
            "pending": bool(transaction.get("pending", False)),
        }
        connection.execute(
            """
            INSERT INTO raw_transactions (
                transaction_id, file_id, account_id, bank_name, transaction_date, posting_date,
                raw_description, merchant_name, amount, category, statement_month, source_file,
                raw_row_text, page_number, parser_method, parser_confidence, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?, ?, NULL, 'plaid', 'high', ?)
            ON CONFLICT(transaction_id) DO UPDATE SET
                file_id = excluded.file_id,
                account_id = excluded.account_id,
                bank_name = excluded.bank_name,
                transaction_date = excluded.transaction_date,
                posting_date = excluded.posting_date,
                raw_description = excluded.raw_description,
                merchant_name = excluded.merchant_name,
                amount = excluded.amount,
                source_file = excluded.source_file,
                raw_row_text = excluded.raw_row_text,
                parser_method = excluded.parser_method,
                parser_confidence = excluded.parser_confidence,
                created_at = excluded.created_at
            """,
            (
                transaction_id,
                file_id,
                account_id,
                institution_name,
                transaction_date,
                posted_date if authorized_date and posted_date != authorized_date else "",
                description,
                merchant,
                amount,
                transaction_date[:7] if len(transaction_date) >= 7 else "",
                source_file,
                json.dumps(audit_fields, ensure_ascii=True, separators=(",", ":")),
                synced_at,
            ),
        )

    def _set_sync_status(self, item_id: str, status: str) -> None:
        with closing(sqlite3.connect(self.config.db_path)) as connection:
            with connection:
                connection.execute(
                    "UPDATE plaid_connections SET sync_status = ? WHERE item_id = ?",
                    (status, item_id),
                )

    def sync_all(self) -> list[dict[str, Any]]:
        with closing(sqlite3.connect(self.config.db_path)) as connection:
            item_ids = [row[0] for row in connection.execute("SELECT item_id FROM plaid_connections")]
        results: list[dict[str, Any]] = []
        for item_id in item_ids:
            try:
                results.append(self.sync_item(str(item_id)))
            except Exception:
                results.append(
                    {
                        "item_id": str(item_id),
                        "status": "sync_error",
                        "message": "Sync failed. Check the Plaid dashboard and local configuration, then retry.",
                    }
                )
        return results

    def disconnect(self, item_id: str) -> None:
        self.token_store.ensure_secure()
        with self._operation_lock:
            access_token = self.token_store.get(item_id)
            if not access_token:
                raise RuntimeError("The token is missing from the OS credential store; local data was not deleted.")
            try:
                self.api_call(self.config, "/item/remove", {"access_token": access_token})
            except PlaidAPIError as exc:
                if exc.code != "ITEM_NOT_FOUND":
                    raise

            with closing(sqlite3.connect(self.config.db_path)) as connection:
                with connection:
                    row = connection.execute(
                        "SELECT file_id FROM plaid_connections WHERE item_id = ?", (item_id,)
                    ).fetchone()
                    if not row:
                        raise ValueError("That Plaid connection is not in the local database.")
                    connection.execute("DELETE FROM raw_transactions WHERE file_id = ?", (row[0],))
                    connection.execute("DELETE FROM raw_statement_files WHERE file_id = ?", (row[0],))
                    connection.execute("DELETE FROM plaid_connections WHERE item_id = ?", (item_id,))
            self.token_store.delete(item_id)


class LocalPlaidHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, handler, service: PlaidLocalService) -> None:
        self.service = service
        super().__init__(address, handler)


class PlaidRequestHandler(BaseHTTPRequestHandler):
    server: LocalPlaidHTTPServer

    def do_GET(self) -> None:
        if self.path == "/":
            self._send(200, PLAID_LINK_HTML.encode("utf-8"), "text/html; charset=utf-8")
        elif self.path == "/health":
            config = self.server.service.config
            database_id = hashlib.sha256(
                str(config.db_path.resolve()).casefold().encode("utf-8")
            ).hexdigest()[:12]
            self._json(
                200,
                {
                    "ready": config.configured,
                    "environment": config.environment,
                    "database_id": database_id,
                    "message": "Plaid credentials configured." if config.configured else "Plaid credentials are not configured.",
                },
            )
        else:
            self._json(404, {"message": "Not found."})

    def do_POST(self) -> None:
        expected_origins = {
            f"http://127.0.0.1:{self.server.server_port}",
            f"http://localhost:{self.server.server_port}",
        }
        if self.headers.get("Origin") not in expected_origins:
            self._json(403, {"message": "This local request was not accepted."})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._json(400, {"message": "Invalid request."})
            return
        if length < 0 or length > MAX_REQUEST_BYTES:
            self._json(413, {"message": "Request is too large."})
            return
        try:
            body = self.rfile.read(length) if length else b"{}"
            payload = json.loads(body.decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError
            result = self._dispatch(payload)
            self._json(200, result)
        except PlaidAPIError as exc:
            self._json(502, {"code": exc.code, "message": exc.message or "Plaid could not complete the request."})
        except (ValueError, json.JSONDecodeError):
            self._json(400, {"message": "Invalid request."})
        except Exception:
            self._json(500, {"message": "The local Plaid workflow failed. Check configuration and retry."})

    def _dispatch(self, payload: dict[str, Any]) -> dict[str, Any]:
        service = self.server.service
        if self.path == "/api/link-token":
            return {"link_token": service.create_link_token()}
        if self.path == "/api/exchange":
            result = service.connect(
                str(payload.get("public_token", "")),
                str(payload.get("institution_id", "")),
                str(payload.get("institution_name", "")),
            )
            return {
                "message": result["message"],
                "status": result["status"],
                "added": result["added"],
                "modified": result["modified"],
                "removed": result["removed"],
            }
        if self.path == "/api/sync":
            return {"results": service.sync_all()}
        if self.path == "/api/disconnect":
            item_id = str(payload.get("item_id", ""))
            if not item_id or len(item_id) > 128:
                raise ValueError("Invalid connection id.")
            service.disconnect(item_id)
            return {"message": "Disconnected and deleted this connection's local transactions."}
        raise ValueError("Unknown local action.")

    def _json(self, status: int, value: dict[str, Any]) -> None:
        self._send(status, json.dumps(value).encode("utf-8"), "application/json; charset=utf-8")

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        # Request paths and query strings are intentionally omitted from local logs.
        sys.stderr.write(f"Plaid local service {self.client_address[0]} request\n")


def run_server() -> None:
    config = PlaidConfig.from_env()
    service = PlaidLocalService(config)
    server = LocalPlaidHTTPServer((config.host, config.port), PlaidRequestHandler, service)
    print(f"Local Plaid Link helper listening at http://127.0.0.1:{config.port}")
    print(f"Environment: {config.environment}; API secrets are read only from this process environment.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    run_server()
