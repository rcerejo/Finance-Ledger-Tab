import io
from datetime import date
from decimal import Decimal
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from api.auth_routes import create_auth_router
from api.statements import create_statements_router
from auth.service import AuthService
from db.models import Account, Base, Connection, Transaction, TransactionSource, User
from ingestion.tenant_importer import TenantStatementImporter
from security.auth import RateLimitHook
from tests.test_auth import MemoryAuthRepository

CSV = b"date,description,amount\n2026-06-01,Synthetic Coffee,-4.25\n"


@pytest.fixture
def platform():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)
    app = FastAPI()
    app.state.auth_service = AuthService(MemoryAuthRepository())
    app.state.auth_rate_limit = RateLimitHook(lambda *_: True)
    app.include_router(create_auth_router(secure_cookies=False))
    app.include_router(create_statements_router(lambda: TenantStatementImporter(sessions)))
    clients = [TestClient(app) for _ in range(2)]
    accounts = []
    for index, client in enumerate(clients):
        email = f"upload-{index}@example.test"
        signup = client.post("/auth/register", json={"email": email, "password": "synthetic-password"})
        assert signup.status_code == 201
        user_id = UUID(signup.json()["user_id"])
        connection_id = uuid4()
        with sessions.begin() as db:
            db.add(User(id=user_id, email=email, password_hash="unused", status="active"))
            db.add(Connection(id=connection_id, user_id=user_id, item_id=str(connection_id),
                              institution_name="Synthetic", environment="sandbox", token_ref="test", status="connected"))
            ids = []
            for _ in range(2):
                account_id = uuid4()
                db.add(Account(id=account_id, connection_id=connection_id, user_id=user_id,
                               provider_account_id=str(account_id), display_name="Checking",
                               account_type="depository", currency="USD"))
                ids.append(account_id)
            accounts.append(ids)
    yield app, clients, accounts, sessions
    for client in clients:
        client.close()
    engine.dispose()


def send(client, account_id, content=CSV, media="text/csv", **headers):
    return client.post(f"/api/accounts/{account_id}/statements", content=content,
                       headers={"Content-Type": media, "X-CSRF-Token": client.cookies["finance_csrf"], **headers})


def test_isolation_and_idempotency(platform):
    app, (alice, bob), ((a, alternate), (b, _)), sessions = platform
    with TestClient(app) as anonymous:
        assert anonymous.post(f"/api/accounts/{a}/statements", content=CSV).status_code == 401
    assert send(alice, a, **{"X-CSRF-Token": ""}).status_code == 403
    assert send(bob, a).json()["detail"]["code"] == "ACCOUNT_NOT_FOUND"
    assert send(alice, a).json()["statement"] == {"status": "imported", "rows": 1, "created": 1, "matched": 0}
    assert send(alice, a).json()["statement"]["status"] == "duplicate"
    assert send(alice, alternate).status_code == 409
    assert send(bob, b).json()["statement"]["created"] == 1
    with sessions() as db:
        assert {row.account_id for row in db.scalars(select(Transaction))} == {a, b}
        assert len(list(db.scalars(select(TransactionSource)))) == 2


def test_rejects_streamed_and_advertised_oversize(platform, monkeypatch):
    _, (alice, _), ((a, _), _), _ = platform
    monkeypatch.setattr("api.statements.MAX_STATEMENT_BYTES", 8)
    assert send(alice, a, b"123456789").status_code == 413
    assert send(alice, a, (chunk for chunk in [b"12345678", b"9"])).status_code == 413


@pytest.mark.parametrize(("content", "media", "code"), [
    (CSV, "application/zip", "UNSUPPORTED_STATEMENT_FORMAT"),
    (CSV, "application/pdf", "INVALID_STATEMENT"),
    (b"", "text/csv", "EMPTY_STATEMENT"),
    (CSV + b"2026-06-01,,\n", "text/csv", "INCOMPLETE_STATEMENT"),
    (CSV + b"2026-06-01,Bad,1e999999999\n", "text/csv", "INVALID_STATEMENT_AMOUNT"),
    (b"date,description,amount,currency\n2026-06-01,Coffee,-1,EUR\n", "text/csv", "STATEMENT_CURRENCY_MISMATCH"),
    (b"date,description,amount,account\n2026-06-01,A,-1,a\n2026-06-01,B,-1,b\n", "text/csv",
     "MULTIPLE_STATEMENT_ACCOUNTS"),
])
def test_validation_is_atomic(platform, content, media, code):
    _, (alice, _), ((a, _), _), sessions = platform
    assert send(alice, a, content, media).json()["detail"]["code"] == code
    with sessions() as db:
        assert db.scalar(select(Transaction)) is None


def test_identical_purchase_rows_match_plaid_at_most_once(platform):
    _, (alice, _), ((a, _), _), sessions = platform
    with sessions.begin() as db:
        user_id = db.get(Account, a).user_id
        tx = Transaction(id=uuid4(), user_id=user_id, account_id=a, transaction_date=date(2026, 6, 1),
                         description="Synthetic Coffee", amount=Decimal("-4.25"), currency="USD")
        db.add(tx)
        db.flush()
        db.add(TransactionSource(id=uuid4(), user_id=user_id, transaction_id=tx.id,
                                 source_type="plaid", source_id="synthetic-plaid-row"))
    result = send(alice, a, CSV + CSV.splitlines(keepends=True)[1]).json()["statement"]
    assert result == {"status": "imported", "rows": 2, "created": 1, "matched": 1}
    with sessions() as db:
        assert sorted(t.amount for t in db.scalars(select(Transaction))) == [Decimal("-4.25")] * 2


def test_generated_text_pdf_uses_real_parser_without_ai(platform):
    _, (alice, _), ((a, _), _), _ = platform
    writer = PdfWriter()
    page = writer.add_blank_page(300, 150)
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({
            NameObject("/F1"): DictionaryObject({
                NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }),
        }),
    })
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F1 12 Tf 20 110 Td (06/01/2026 Synthetic Coffee -4.25) Tj ET")
    page.replace_contents(stream)
    output = io.BytesIO()
    writer.write(output)
    with patch("ingestion.statement_parser.parse_with_llm", side_effect=AssertionError("AI is disabled")) as ai:
        response = send(alice, a, output.getvalue(), "application/pdf")
    ai.assert_not_called()
    assert response.status_code == 200, response.json()
    assert response.json()["statement"]["created"] == 1
