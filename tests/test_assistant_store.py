"""Synthetic persistence tests; set FINANCE_TEST_POSTGRES_URL for live RLS checks."""
import importlib
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import DateTime, bindparam, create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker

from contracts.platform import TenantScope
from db.assistant_store import AssistantStore
from db.models import User


@pytest.fixture(params=["sqlite", "postgresql"])
def database(request):
    if request.param == "postgresql":
        url = os.getenv("FINANCE_TEST_POSTGRES_URL")
        if not url:
            pytest.skip("migrated, disposable PostgreSQL runtime URL required")
    else:
        url = "sqlite://"
    engine = create_engine(url, pool_size=1, max_overflow=2) if url != "sqlite://" else create_engine(url)
    try:
        if request.param == "sqlite":
            migration = importlib.import_module("migrations.versions.0003_assistant_persistence")
            with engine.begin() as db:
                db.exec_driver_sql("PRAGMA foreign_keys = ON")
                User.__table__.create(db)
                with Operations.context(MigrationContext.configure(db)):
                    migration.upgrade()
                    importlib.import_module("migrations.versions.0004_planning_preferences").upgrade()
        sessions = sessionmaker(engine)
        users = [TenantScope(uuid4()), TenantScope(uuid4())]
        with sessions.begin() as db:
            for user in users:
                db.add(User(id=user.user_id, email=f"{user.user_id}@example.test",
                            password_hash="synthetic-unused-hash"))
        yield engine, sessions, users
    finally:
        engine.dispose()


def _scope(db, user):
    if db.dialect.name == "postgresql":
        db.execute(text("SELECT set_config('app.user_id', :user_id, true)"),
                   {"user_id": str(user.user_id)})


def _proposal(kind="budget"):
    return {"id": str(uuid4()), "kind": kind, "label": "Groceries",
            "currency": "USD", "amount": "150.25"}


def test_revision_history_and_owner_checks(database):
    _, sessions, (owner, other) = database
    store = AssistantStore(sessions, max_messages=2)
    conversation = store.create(owner, " Synthetic chat ")
    id = UUID(conversation["id"])
    assert conversation["title"] == "Synthetic chat"
    assert conversation["revision"] == 0 and conversation["messages"] == []
    for i in range(3):
        conversation = store.append(owner, id, i, f"Question {i}", {"answer": i}, {"turn": i})
    assert conversation == store.read(owner, id)
    assert store.list(owner) == [{k: v for k, v in conversation.items() if k not in ("context", "messages")}]
    assert conversation["revision"] == 3 and conversation["context"] == {"turn": 2}
    assert [turn["question"] for turn in conversation["messages"]] == ["Question 1", "Question 2"]
    with pytest.raises(ValueError):
        store.append(owner, id, 2, "Stale", {}, {})
    assert store.list(other) == []
    for call in (lambda: store.read(other, id), lambda: store.delete(other, id),
                 lambda: store.append(other, id, 3, "Foreign", {}, {}),
                 lambda: store.confirm(other, id, uuid4())):
        with pytest.raises(LookupError):
            call()
    assert store.read(owner, id) == conversation
    store.delete(owner, id)
    with pytest.raises(LookupError):
        store.read(owner, id)


def test_confirmation_consumes_only_latest_trusted_proposal(database):
    _, sessions, (owner, other) = database
    store = AssistantStore(sessions)
    id = store.create(owner, "Synthetic preferences")["id"]
    stale, latest = _proposal(), _proposal("goal")
    store.append(owner, id, 0, "Propose budget", {"proposal": stale}, {})
    store.append(owner, id, 1, "Propose goal", {"proposal": latest}, {})
    turns = store.read(owner, id)["messages"]
    assert [turn["result"]["proposal"]["status"] for turn in turns] == ["superseded", "pending"]
    for proposal_id in (stale["id"], uuid4()):
        with pytest.raises(ValueError):
            store.confirm(owner, id, proposal_id)
    assert store.list_preferences(owner) == []
    saved = store.confirm(owner, id, UUID(latest["id"]))
    assert {key: saved[key] for key in latest} == latest
    assert store.read(owner, id)["revision"] == 3
    assert store.read(owner, id)["messages"][-1]["result"]["proposal"]["status"] == "confirmed"
    with pytest.raises(ValueError):
        store.confirm(owner, id, latest["id"])
    assert store.list_preferences(other) == []
    store.delete(owner, id)
    another = store.create(owner, "Copied proposal")["id"]
    store.append(owner, another, 0, "Synthetic replay", {"proposal": latest}, {})
    with pytest.raises(ValueError):
        store.confirm(owner, another, latest["id"])
    assert store.read(owner, another)["revision"] == 1
    assert store.list_preferences(owner) == [saved]


def test_latest_values_and_saved_reset_keep_immutable_audit(database):
    engine, sessions, (owner, _) = database
    store = AssistantStore(sessions)
    id = store.create(owner, "Savings progress")["id"]

    def append(kind, label, amount):
        proposal = {**_proposal(kind), "label": label, "amount": amount}
        rev = store.read(owner, id)["revision"]
        store.append(owner, id, rev, "Set preference", {"proposal": proposal}, {})
        return proposal["id"]

    for kind in ("budget", "goal"):
        invalid = append(kind, "Groceries", "0.00")
        with pytest.raises(ValueError):
            store.confirm(owner, id, invalid)
    first = store.confirm(owner, id, append("saved", "Straße", "100"))
    target = store.confirm(owner, id, append("goal", "STRASSE", "1000"))
    reset = store.confirm(owner, id, append("saved", "STRASSE", "0"))
    assert {item["id"]: item for item in store.list_preferences(owner)} == {
        reset["id"]: reset, target["id"]: target,
    }
    with engine.begin() as db:
        _scope(db, owner)
        assert db.scalar(text("SELECT count(*) FROM assistant_preferences")) == 3
    assert first["id"] != reset["id"]
    assert store.read(owner, id)["messages"][-3]["result"]["proposal"]["status"] == "confirmed"


def test_conversation_list_is_bounded(database):
    engine, sessions, (owner, _) = database
    store = AssistantStore(sessions)
    first = store.create(owner, "Oldest")["id"]
    with engine.begin() as db:
        _scope(db, owner)
        db.execute(text("UPDATE assistant_conversations SET updated_at = :stamp WHERE id = :id")
                   .bindparams(bindparam("stamp", type_=DateTime(timezone=True))),
                   {"stamp": datetime.now(UTC) - timedelta(days=1),
                    "id": UUID(first) if engine.dialect.name == "postgresql" else UUID(first).hex})
    for _ in range(100):
        store.create(owner, "Recent")
    listed = store.list(owner)
    assert len(listed) == 100
    assert first not in {row["id"] for row in listed}
    assert store.read(owner, first)["title"] == "Oldest"


def test_planning_edit_delete_and_replay(database):
    _, sessions, (owner, other) = database
    store = AssistantStore(sessions)
    thread = store.create(owner, "Synthetic plan")["id"]
    goal = {**_proposal("goal"), "label": "Straße"}
    later = {**goal, "id": str(uuid4())}
    for rev, proposal in ((0, goal), (2, later)):
        store.append(owner, thread, rev, "Set goal", {"proposal": proposal}, {})
        store.confirm(owner, thread, proposal["id"])
    target = date(2027, 3, 1)
    payload = dict(kind="goal", label="STRASSE", currency="USD", amount=Decimal("200"), target_date=target)
    updated = store.save_preference(owner, **payload)
    assert updated["id"] == later["id"] and updated["target_date"] == target.isoformat()
    identifier = UUID(updated["id"])
    with pytest.raises(LookupError):
        store.save_preference(other, **payload, id=identifier)
    with pytest.raises(LookupError):
        store.delete_preference(other, identifier)
    renamed = store.save_preference(owner, **{**payload, "label": "Travel"}, id=identifier)
    assert store.list_preferences(owner) == [renamed]
    store.delete_preference(owner, identifier)
    assert store.list_preferences(owner) == []
    store.append(owner, thread, 4, "Replay old action", {"proposal": goal}, {})
    with pytest.raises(ValueError):
        store.confirm(owner, thread, goal["id"])
    assert store.list_preferences(owner) == []
    recreated = store.save_preference(owner, **payload)
    assert recreated["id"] not in {goal["id"], later["id"]}


def test_retention_prunes_only_current_tenant(database):
    engine, sessions, users = database
    store = AssistantStore(sessions, retention_days=7)
    ids = [store.create(user, "Expired")["id"] for user in users]
    active_id = store.create(users[0], "Active")["id"]
    for user, id in zip(users, ids):
        with engine.begin() as db:
            _scope(db, user)
            db.execute(text("UPDATE assistant_conversations SET updated_at = :stamp WHERE id = :id")
                       .bindparams(bindparam("stamp", type_=DateTime(timezone=True))),
                       {"stamp": datetime.now(UTC) - timedelta(days=8),
                        "id": UUID(id) if engine.dialect.name == "postgresql" else UUID(id).hex})
    assert [row["id"] for row in store.list(users[0])] == [active_id]
    for user in users:
        with engine.begin() as db:
            if engine.dialect.name != "postgresql":
                count = db.scalar(text("SELECT count(*) FROM assistant_conversations WHERE user_id = :uid"),
                                  {"uid": user.user_id.hex})
            else:
                _scope(db, user)
                count = db.scalar(text("SELECT count(*) FROM assistant_conversations"))
            assert count == 1
    assert store.list(users[1]) == []


def test_postgres_rls_and_atomic_writes(database):
    engine, sessions, (owner, other) = database
    if engine.dialect.name != "postgresql":
        pytest.skip("PostgreSQL-only RLS and concurrent writer check")
    store = AssistantStore(sessions)
    id = store.create(owner, "Concurrent writes")["id"]
    proposal = _proposal()

    def race(call):
        gate = Barrier(2, timeout=10)

        def run():
            gate.wait()
            try:
                call()
                return "saved"
            except ValueError:
                return "conflict"

        with ThreadPoolExecutor(2) as workers:
            assert sorted(workers.map(lambda _: run(), range(2))) == ["conflict", "saved"]

    race(lambda: store.append(owner, id, 0, "Budget?", {"proposal": proposal}, {}))
    race(lambda: store.confirm(owner, id, proposal["id"]))
    assert store.read(owner, id)["revision"] == 2
    assert len(store.list_preferences(owner)) == 1
    with engine.begin() as db:
        for table in ("assistant_conversations", "assistant_preferences"):
            assert db.scalar(text(f"SELECT count(*) FROM {table}")) == 0
        assert db.scalar(text("""
            SELECT NOT (rolsuper OR rolbypassrls)
            FROM pg_roles WHERE rolname = current_user
        """))
        _scope(db, other)
        for table in ("assistant_conversations", "assistant_preferences"):
            assert db.scalar(text(f"SELECT count(*) FROM {table}")) == 0
        assert db.execute(text("DELETE FROM assistant_conversations WHERE id = :id"),
                          {"id": UUID(id)}).rowcount == 0
        with pytest.raises(DBAPIError, match="row-level security"), db.begin_nested():
            db.execute(text("""
                INSERT INTO assistant_preferences (user_id, id, kind, label, currency, amount, created_at)
                VALUES (:owner, :id, 'goal', 'Foreign', 'USD', '1', now())
            """), {"owner": owner.user_id, "id": uuid4()})
