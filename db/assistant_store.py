"""Tenant-scoped persistence for trusted assistant turns and confirmed preferences."""
from __future__ import annotations

import os
import re
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from contracts.platform import TenantScope


_metadata = sa.MetaData()
_json = sa.JSON().with_variant(sa.dialects.postgresql.JSONB(), "postgresql")
_threads = sa.Table(
    "assistant_conversations", _metadata,
    sa.Column("id", sa.Uuid, primary_key=True),
    sa.Column("user_id", sa.Uuid, nullable=False),
    sa.Column("title", sa.String(200), nullable=False),
    sa.Column("revision", sa.BigInteger, nullable=False),
    sa.Column("context", _json, nullable=False),
    sa.Column("messages", _json, nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
)
_preferences = sa.Table(
    "assistant_preferences", _metadata,
    sa.Column("user_id", sa.Uuid, primary_key=True),
    sa.Column("id", sa.Uuid, primary_key=True),
    sa.Column("kind", sa.String(6), nullable=False),
    sa.Column("label", sa.String(200), nullable=False),
    sa.Column("currency", sa.String(3), nullable=False),
    sa.Column("amount", sa.String(24), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("target_date", sa.Date),
    sa.Column("archived_at", sa.DateTime(timezone=True)),
)


def _uuid(value: UUID | str) -> UUID:
    return value if isinstance(value, UUID) else UUID(str(value))


def _serialize(row) -> dict:
    result = dict(row)
    del result["user_id"]
    result.pop("archived_at", None)
    if result.get("target_date") is not None:
        result["target_date"] = result["target_date"].isoformat()
    result["id"] = str(result["id"])
    for key in ("created_at", "updated_at"):
        if key in result:
            stamp = result[key]
            result[key] = (stamp if stamp.tzinfo else stamp.replace(tzinfo=UTC)).isoformat()
    return result


def _turn_with_status(turn: dict, status: str) -> dict:
    result = turn["result"]
    return {**turn, "result": {**result, "proposal": {**result["proposal"], "status": status}}}


class AssistantStore:
    """Persist trusted server results only; never pass client-supplied result JSON to append.

    Retention is based on conversation inactivity. Successful store calls lazily
    delete expired conversations for the current tenant. Preferences survive
    conversation deletion and expiry, and their IDs also prevent proposal reuse.
    """

    def __init__(self, sessions, *, retention_days: int | None = None, max_messages: int = 30):
        self.sessions = sessions
        self.retention_days = (
            int(os.getenv("FINANCE_ASSISTANT_RETENTION_DAYS", "90"))
            if retention_days is None else retention_days
        )
        if not 1 <= self.retention_days <= 36500 or max_messages < 1:
            raise ValueError("Invalid assistant retention or history limit")
        self.max_messages = max_messages

    @contextmanager
    def _transaction(self, scope: TenantScope, *, preference_write=False):
        owner = scope.user_id
        with self.sessions.begin() as db:
            if db.get_bind().dialect.name == "postgresql":
                db.execute(sa.text("SELECT set_config('app.user_id', :uid, true)"), {"uid": str(owner)})
                if preference_write:
                    db.execute(sa.text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                               {"key": f"assistant_preferences:{owner}"})
            now = datetime.now(UTC)
            db.execute(_threads.delete().where(
                _threads.c.user_id == owner,
                _threads.c.updated_at <= now - timedelta(days=self.retention_days),
            ))
            yield db, owner, now

    @staticmethod
    def _owned(owner, conversation_id):
        return (_threads.c.user_id == owner, _threads.c.id == _uuid(conversation_id))

    @classmethod
    def _read(cls, db, owner, conversation_id, *, lock=False):
        query = sa.select(_threads).where(*cls._owned(owner, conversation_id))
        row = db.execute(query.with_for_update() if lock else query).mappings().one_or_none()
        if row is None:
            raise LookupError("Conversation not found")
        return row

    @classmethod
    def _advance(cls, db, owner, conversation_id, revision, now, **values):
        row = db.execute(
            _threads.update().where(*cls._owned(owner, conversation_id), _threads.c.revision == revision)
            .values(revision=revision + 1, updated_at=now, **values)
            .returning(*_threads.c)
        ).mappings().one_or_none()
        if row is None:
            raise ValueError("Conversation revision changed")
        return row

    def create(self, scope: TenantScope, title: str) -> dict:
        title = title.strip()
        if not 1 <= len(title) <= 200:
            raise ValueError("Conversation title must contain 1 to 200 characters")
        with self._transaction(scope) as (db, owner, now):
            row = db.execute(_threads.insert().values(
                id=uuid4(), user_id=owner, title=title, revision=0, context={}, messages=[],
                created_at=now, updated_at=now,
            ).returning(*_threads.c)).mappings().one()
            return _serialize(row)

    def list(self, scope: TenantScope) -> list[dict]:
        with self._transaction(scope) as (db, owner, _):
            metadata = [column for column in _threads.c if column.name not in ("context", "messages")]
            rows = db.execute(sa.select(*metadata).where(_threads.c.user_id == owner)
                              .order_by(_threads.c.updated_at.desc(), _threads.c.id).limit(100)).mappings()
            return [_serialize(row) for row in rows]

    def read(self, scope: TenantScope, id: UUID | str) -> dict:
        with self._transaction(scope) as (db, owner, _):
            return _serialize(self._read(db, owner, id))

    def delete(self, scope: TenantScope, id: UUID | str) -> None:
        with self._transaction(scope) as (db, owner, _):
            if not db.execute(_threads.delete().where(*self._owned(owner, id))).rowcount:
                raise LookupError("Conversation not found")

    def append(self, scope: TenantScope, id: UUID | str, expected_revision: int,
               question: str, result: dict, context: dict) -> dict:
        with self._transaction(scope) as (db, owner, now):
            row = self._read(db, owner, id)
            if row["revision"] != expected_revision:
                raise ValueError("Conversation revision changed")
            messages = []
            for turn in row["messages"]:
                proposal = turn["result"].get("proposal")
                if isinstance(proposal, dict) and proposal.get("status", "pending") == "pending":
                    turn = _turn_with_status(turn, "superseded")
                messages.append(turn)
            turn = {"question": question, "result": result}
            messages.append(_turn_with_status(turn, "pending") if isinstance(result.get("proposal"), dict) else turn)
            return _serialize(self._advance(db, owner, id, expected_revision, now,
                                            messages=messages[-self.max_messages:], context=context))

    @staticmethod
    def _preference_key(row):
        return row["kind"], row["label"].casefold(), row["currency"]

    @staticmethod
    def _active_preferences(db, owner):
        return db.execute(sa.select(_preferences).where(
            _preferences.c.user_id == owner, _preferences.c.archived_at.is_(None),
        ).order_by(_preferences.c.created_at.desc(), _preferences.c.id)).mappings().all()

    @classmethod
    def _latest_preferences(cls, rows):
        latest = {}
        for row in rows:
            latest.setdefault(cls._preference_key(row), row)
        return latest

    def list_preferences(self, scope: TenantScope) -> list[dict]:
        with self._transaction(scope) as (db, owner, _):
            return [_serialize(row) for row in self._latest_preferences(self._active_preferences(db, owner)).values()]

    @classmethod
    def _archive_key(cls, db, owner, now, rows, key, *, keep=None):
        keys = {key}
        if key[0] == "goal":
            keys.add(("saved", *key[1:]))
        ids = [row["id"] for row in rows if row["id"] != keep and cls._preference_key(row) in keys]
        if ids:
            db.execute(_preferences.update().where(_preferences.c.user_id == owner,
                                                  _preferences.c.id.in_(ids)).values(archived_at=now))

    def save_preference(self, scope: TenantScope, *, kind: str, label: str, currency: str,
                        amount: Decimal, target_date: date | None, id: UUID | None = None,
                        preserve_target_date: bool = False) -> dict:
        with self._transaction(scope, preference_write=True) as (db, owner, now):
            rows = self._active_preferences(db, owner)
            latest = self._latest_preferences(rows)
            values = dict(kind=kind, label=label, currency=currency, amount=format(amount.normalize(), "f"),
                          target_date=target_date)
            key = self._preference_key(values)
            match = latest.get(key)
            if id is not None:
                current = next((row for row in latest.values() if row["id"] == id and row["kind"] == kind), None)
                if current is None:
                    raise LookupError("Preference not found")
                if match is not None and match["id"] != id:
                    raise ValueError("Preference already exists")
                old_key = self._preference_key(current)
                if old_key != key:
                    self._archive_key(db, owner, now, rows, old_key, keep=id)
                match = current
            if match is None:
                statement = _preferences.insert().values(user_id=owner, id=uuid4(), created_at=now, **values)
            else:
                values.pop("kind")
                if preserve_target_date:
                    values.pop("target_date")
                statement = _preferences.update().where(_preferences.c.user_id == owner,
                                                         _preferences.c.id == match["id"]).values(**values)
            return _serialize(db.execute(statement.returning(*_preferences.c)).mappings().one())

    def delete_preference(self, scope: TenantScope, id: UUID) -> None:
        with self._transaction(scope, preference_write=True) as (db, owner, now):
            rows = self._active_preferences(db, owner)
            latest = self._latest_preferences(rows)
            key = next((key for key, row in latest.items() if row["id"] == id and key[0] != "saved"), None)
            if key is None:
                raise LookupError("Preference not found")
            self._archive_key(db, owner, now, rows, key)

    def confirm(self, scope: TenantScope, id: UUID | str, proposal_id: UUID | str) -> dict:
        proposal_id = _uuid(proposal_id)
        with self._transaction(scope, preference_write=True) as (db, owner, now):
            row = self._read(db, owner, id, lock=True)
            result = row["messages"][-1]["result"] if row["messages"] else {}
            proposal = result.get("proposal")
            if not isinstance(proposal, dict) or proposal.get("id") != str(proposal_id):
                raise ValueError("Proposal is not in the latest turn")
            if proposal.get("status", "pending") != "pending":
                raise ValueError("Proposal is not pending")
            kind, label = proposal.get("kind"), proposal.get("label")
            currency, amount = proposal.get("currency"), proposal.get("amount")
            if (kind not in ("budget", "goal", "saved")
                    or not isinstance(label, str) or not label.strip() or len(label) > 200
                    or not isinstance(currency, str) or not re.fullmatch(r"[A-Z]{3}", currency)
                    or not isinstance(amount, str) or not re.fullmatch(r"[0-9]{1,18}(?:\.[0-9]{1,4})?", amount)
                    or (kind != "saved" and Decimal(amount) == 0)):
                raise ValueError("Invalid stored proposal")
            active = self._active_preferences(db, owner)
            identity = (kind, label.casefold(), currency)
            existing = self._latest_preferences(active).get(identity)
            insert = pg_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
            saved = db.execute(insert(_preferences).values(
                user_id=owner, id=proposal_id, kind=kind, label=label, currency=currency,
                amount=amount, created_at=now, target_date=existing["target_date"] if existing else None,
            ).on_conflict_do_nothing(index_elements=["user_id", "id"])
              .returning(*_preferences.c)).mappings().one_or_none()
            if saved is None:
                raise ValueError("Proposal was already confirmed")
            older = [item["id"] for item in active if self._preference_key(item) == identity]
            if older:
                db.execute(_preferences.update().where(
                    _preferences.c.user_id == owner, _preferences.c.id.in_(older)
                ).values(archived_at=now))
            messages = [*row["messages"][:-1], _turn_with_status(row["messages"][-1], "confirmed")]
            self._advance(db, owner, id, row["revision"], now, messages=messages)
            return _serialize(saved)
