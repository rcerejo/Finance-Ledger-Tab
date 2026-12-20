from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import create_engine, or_, select, update, text
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session as OrmSession, sessionmaker

from contracts.platform import (AccountRecord, AuthenticatedUser, AuthRepository, ConnectionRecord, ConnectionStatus, FinanceRepository, PlaidEnvironment, SessionRecord, SyncCursor, SyncResult, SyncStatus, TenantScope, TransactionChange, TransactionFilter, TransactionView, UserRecord, WebhookEventRecord, WebhookStatus)
from db.models import Account, Base, Connection, Session, Transaction, TransactionSource, User, SyncState, SyncRun, WebhookEvent


def normalize_email(email: str) -> str:
    return email.strip().casefold()


class PostgresRepositories(AuthRepository, FinanceRepository):
    """Contract implementation. Set tenant RLS context inside every scoped transaction."""

    def __init__(self, url: str, *, create_schema: bool = False):
        self.engine = create_engine(url, pool_pre_ping=True)
        self.sessions = sessionmaker(self.engine, expire_on_commit=False)
        if create_schema:
            Base.metadata.create_all(self.engine)

    @staticmethod
    def _tenant(db: OrmSession, user: TenantScope) -> None:
        if db.bind.dialect.name == "postgresql":
            db.execute(text("SELECT set_config('app.user_id', :uid, true)"), {"uid": str(user.user_id)})

    @staticmethod
    def _session_hash(db: OrmSession, token_hash: str) -> None:
        if db.bind.dialect.name == "postgresql":
            db.execute(text("SELECT set_config('app.session_token_hash', :token_hash, true)"),
                       {"token_hash": token_hash})

    def create_user(self, email: str, password_hash: str) -> UserRecord:
        try:
            with self.sessions.begin() as db:
                row = User(id=uuid4(), email=normalize_email(email), password_hash=password_hash, status="active")
                db.add(row); db.flush()
                return UserRecord(row.id, row.email, row.status)
        except IntegrityError as exc:
            raise ValueError("Email is already registered") from exc

    def get_user_with_password_hash(self, email: str):
        with self.sessions() as db:
            row = db.scalar(select(User).where(User.email == normalize_email(email)))
            return (UserRecord(row.id, row.email, row.status), row.password_hash) if row else None

    def create_session(self, user_id: UUID, session_token_hash: str, csrf_token_hash: str, expires_at: datetime) -> SessionRecord:
        with self.sessions.begin() as db:
            self._session_hash(db, session_token_hash)
            row = Session(id=uuid4(), user_id=user_id, token_hash=session_token_hash, csrf_hash=csrf_token_hash, expires_at=expires_at)
            db.add(row); db.flush()
            return SessionRecord(row.id, row.user_id, row.expires_at)

    def get_active_session(self, session_token_hash: str, now: datetime):
        with self.sessions() as db:
            self._session_hash(db, session_token_hash)
            row = db.scalar(select(Session).where(Session.token_hash == session_token_hash, Session.revoked_at.is_(None), Session.expires_at > now))
            return SessionRecord(row.id, row.user_id, row.expires_at) if row else None

    def verify_csrf_token(self, session_token_hash: str, csrf_token_hash: str) -> bool:
        with self.sessions() as db:
            self._session_hash(db, session_token_hash)
            row=db.scalar(select(Session.id).where(Session.token_hash==session_token_hash,Session.csrf_hash==csrf_token_hash,Session.revoked_at.is_(None)))
            return row is not None

    def revoke_session(self, session_token_hash: str, revoked_at: datetime) -> None:
        with self.sessions.begin() as db:
            self._session_hash(db, session_token_hash)
            db.execute(update(Session).where(Session.token_hash == session_token_hash, Session.revoked_at.is_(None)).values(revoked_at=revoked_at))

    def _conn(self, db, user, cid, *, lock=False):
        self._tenant(db, user)
        query = select(Connection).where(Connection.user_id == user.user_id, Connection.id == cid)
        return db.scalar(query.with_for_update() if lock else query)

    @staticmethod
    def _connection(row):
        return ConnectionRecord(row.id,row.user_id,row.item_id,row.institution_id,row.institution_name,PlaidEnvironment(row.environment),row.token_ref,ConnectionStatus(row.status),row.last_successful_sync_at,row.last_error_code)

    def get_connection(self, user, connection_id):
        with self.sessions() as db:
            row=self._conn(db,user,connection_id); return self._connection(row) if row else None

    def list_connections(self, user):
        with self.sessions() as db:
            self._tenant(db,user)
            return tuple(self._connection(r) for r in db.scalars(select(Connection).where(Connection.user_id==user.user_id)))

    def create_connection(self,user,connection_id,item_id,institution_id,institution_name,token_ref,environment):
        if environment is not PlaidEnvironment.SANDBOX: raise ValueError("Only Plaid Sandbox is enabled")
        with self.sessions.begin() as db:
            self._tenant(db,user); r=Connection(id=connection_id,user_id=user.user_id,item_id=item_id,institution_id=institution_id,institution_name=institution_name,environment=environment.value,token_ref=token_ref,status=ConnectionStatus.PENDING.value); db.add(r); db.flush(); return self._connection(r)

    def update_connection_token_ref(self,user,connection_id,token_ref):
        with self.sessions.begin() as db:
            self._tenant(db,user); db.execute(update(Connection).where(Connection.user_id==user.user_id,Connection.id==connection_id).values(token_ref=token_ref))

    def set_connection_status(self,user,connection_id,status,safe_error_code=None):
        with self.sessions.begin() as db:
            self._tenant(db,user); db.execute(update(Connection).where(Connection.user_id==user.user_id,Connection.id==connection_id).values(status=status.value,last_error_code=safe_error_code))

    def upsert_accounts(self,user,connection_id,accounts):
        with self.sessions.begin() as db:
            if self._conn(db,user,connection_id,lock=True) is None: raise LookupError("Connection not found")
            for a in accounts:
                if a.user_id != user.user_id or a.connection_id != connection_id: raise ValueError("Account tenant/connection mismatch")
                r=db.scalar(select(Account).where(Account.connection_id==connection_id,Account.provider_account_id==a.provider_account_id))
                vals=dict(display_name=a.display_name,mask=a.mask,account_type=a.account_type,account_subtype=a.account_subtype,currency=a.currency,current_balance=a.current_balance,available_balance=a.available_balance,balance_as_of=a.balance_as_of)
                if r: 
                    for k,v in vals.items(): setattr(r,k,v)
                else: db.add(Account(id=a.id,user_id=user.user_id,connection_id=connection_id,provider_account_id=a.provider_account_id,**vals))

    @staticmethod
    def _account_view(r):
        return AccountRecord(r.id,r.user_id,r.connection_id,r.provider_account_id,r.display_name,r.mask,r.account_type,r.account_subtype,r.currency,r.current_balance,r.available_balance,r.balance_as_of)

    def list_accounts(self,user):
        with self.sessions() as db:
            self._tenant(db,user); return tuple(self._account_view(r) for r in db.scalars(select(Account).where(Account.user_id==user.user_id)))

    def create_statement_account(self, user: AuthenticatedUser, name: str, currency: str) -> AccountRecord:
        with self.sessions.begin() as db:
            self._tenant(db, user)
            account_id = uuid4()
            row = Account(id=account_id, user_id=user.user_id, provider_account_id=str(account_id),
                          display_name=name, account_type="statement", currency=currency)
            db.add(row)
            db.flush()
            return self._account_view(row)

    @staticmethod
    def _visible_transactions(user: TenantScope):
        return select(Transaction).where(
            Transaction.user_id == user.user_id, Transaction.removed_at.is_(None),
        )

    @staticmethod
    def _transaction_views(db, user: TenantScope, rows) -> tuple[TransactionView, ...]:
        if not rows:
            return ()
        references = {row.id: [] for row in rows}
        query = select(TransactionSource.transaction_id, TransactionSource.source_id).where(
            TransactionSource.user_id == user.user_id,
            TransactionSource.transaction_id.in_(references),
        ).order_by(TransactionSource.source_id)
        for transaction_id, source_id in db.execute(query):
            references[transaction_id].append(source_id)
        return tuple(
            TransactionView(
                row.id, row.account_id, row.transaction_date, row.authorized_date,
                row.posting_date, row.description, row.merchant_name, row.amount,
                row.currency, row.pending, row.category, tuple(references[row.id]),
            )
            for row in rows
        )

    def list_transactions(self, user: TenantScope, filters: TransactionFilter):
        sort_columns = {
            "transaction_date": Transaction.transaction_date,
            "date": Transaction.transaction_date,
            "authorized_date": Transaction.authorized_date,
            "posting_date": Transaction.posting_date,
            "amount": Transaction.amount,
            "merchant_name": Transaction.merchant_name,
            "merchant": Transaction.merchant_name,
            "category": Transaction.category,
            "description": Transaction.description,
        }
        sort_column = sort_columns[filters.sort]
        order = sort_column.asc() if filters.direction == "asc" else sort_column.desc()
        with self.sessions() as db:
            self._tenant(db, user)
            query = self._visible_transactions(user)
            if filters.start_date:
                query = query.where(Transaction.transaction_date >= filters.start_date)
            if filters.end_date:
                query = query.where(Transaction.transaction_date <= filters.end_date)
            if filters.account_id:
                query = query.where(Transaction.account_id == filters.account_id)
            if filters.category:
                query = query.where(Transaction.category == filters.category)
            if filters.q:
                query = query.where(or_(
                    Transaction.description.icontains(filters.q, autoescape=True),
                    Transaction.merchant_name.icontains(filters.q, autoescape=True),
                    Transaction.category.icontains(filters.q, autoescape=True),
                ))
            if filters.merchant:
                query = query.where(Transaction.merchant_name.icontains(filters.merchant, autoescape=True))
            if filters.min_amount is not None:
                query = query.where(Transaction.amount >= filters.min_amount)
            if filters.max_amount is not None:
                query = query.where(Transaction.amount <= filters.max_amount)
            if filters.status == "pending":
                query = query.where(Transaction.pending.is_(True))
            elif filters.status == "posted" or not filters.include_pending:
                query = query.where(Transaction.pending.is_(False))
            rows = db.scalars(query.order_by(order.nulls_last(), Transaction.id.asc())
                              .limit(min(filters.limit, 500)).offset(filters.offset)).all()
            return self._transaction_views(db, user, rows)

    def get_transaction(self, user: TenantScope, transaction_id: UUID) -> TransactionView | None:
        with self.sessions() as db:
            self._tenant(db, user)
            row = db.scalar(self._visible_transactions(user).where(Transaction.id == transaction_id))
            return self._transaction_views(db, user, [row])[0] if row is not None else None

    def apply_transaction_sync(self,user,connection_id,added,modified,removed_provider_ids,next_cursor,completed_at,expected_cursor_revision):
        counts=[0,0,0]
        with self.sessions.begin() as db:
            conn = self._conn(db,user,connection_id,lock=True)
            if conn is None or conn.status == ConnectionStatus.DISCONNECTED.value:
                raise LookupError("Connection not found")
            amap={a.provider_account_id:a for a in db.scalars(select(Account).where(Account.user_id==user.user_id,Account.connection_id==connection_id))}
            state=db.get(SyncState,(user.user_id,connection_id,"transactions"))
            revision=state.revision if state else 0
            if revision != expected_cursor_revision: raise RuntimeError("SYNC_CURSOR_REVISION_CONFLICT")
            for group,index in ((added,0),(modified,1)):
                for change in group:
                    account=amap.get(change.provider_account_id)
                    if not account: raise ValueError("Unknown provider account mapping")
                    src=db.scalar(select(TransactionSource).where(TransactionSource.user_id==user.user_id,TransactionSource.source_type=="plaid",TransactionSource.source_id==change.provider_transaction_id))
                    tx=db.get(Transaction,src.transaction_id) if src else None
                    if tx and tx.user_id != user.user_id: raise ValueError("Tenant mismatch")
                    vals=dict(account_id=account.id,transaction_date=change.transaction_date,authorized_date=change.authorized_date,posting_date=change.posting_date,description=change.description,merchant_name=change.merchant_name,amount=change.amount,currency=change.currency,pending=change.pending,removed_at=None)
                    if tx:
                        for k,v in vals.items(): setattr(tx,k,v)
                    else:
                        tx=Transaction(id=uuid4(),user_id=user.user_id,category="Uncategorized",**vals);db.add(tx);db.flush();db.add(TransactionSource(id=uuid4(),user_id=user.user_id,transaction_id=tx.id,source_type="plaid",source_id=change.provider_transaction_id))
                    if change.pending_transaction_id:
                        pending_src=db.scalar(select(TransactionSource).where(TransactionSource.user_id==user.user_id,TransactionSource.source_type=="plaid",TransactionSource.source_id==change.pending_transaction_id))
                        if pending_src and pending_src.transaction_id != tx.id:
                            pending_tx=db.scalar(select(Transaction).where(Transaction.id==pending_src.transaction_id,Transaction.user_id==user.user_id))
                            if pending_tx:
                                # Keep original provenance while marking the pending row as superseded.
                                pending_tx.removed_at=completed_at
                                db.add(TransactionSource(id=uuid4(),user_id=user.user_id,transaction_id=tx.id,source_type="plaid_pending",source_id=change.pending_transaction_id,match_method="pending_transaction_id",match_confidence=Decimal("1.0000")))
                    counts[index]+=1
            for pid in removed_provider_ids:
                src=db.scalar(select(TransactionSource).where(TransactionSource.user_id==user.user_id,TransactionSource.source_type=="plaid",TransactionSource.source_id==pid))
                if src:
                    tx=db.scalar(select(Transaction).where(Transaction.id==src.transaction_id,Transaction.user_id==user.user_id))
                    if tx: tx.removed_at=completed_at; counts[2]+=1
            if state is None: db.add(SyncState(user_id=user.user_id,connection_id=connection_id,product="transactions",cursor=next_cursor,revision=1))
            else: state.cursor=next_cursor;state.updated_at=completed_at;state.revision+=1
            conn.last_successful_sync_at=completed_at;conn.last_error_code=None;conn.status=ConnectionStatus.CONNECTED.value
            db.add(SyncRun(id=uuid4(),user_id=user.user_id,connection_id=connection_id,status=SyncStatus.SUCCEEDED.value,started_at=completed_at,completed_at=completed_at,added=counts[0],modified=counts[1],removed=counts[2]))
        return SyncResult(connection_id,SyncStatus.SUCCEEDED,*counts,completed_at)

    def record_sync_failure(self,user,connection_id,safe_error_code,occurred_at):
        with self.sessions.begin() as db:
            self._tenant(db,user); conn=db.scalar(select(Connection).where(Connection.user_id==user.user_id,Connection.id==connection_id))
            if conn and conn.status != ConnectionStatus.DISCONNECTED.value:
                conn.status=ConnectionStatus.SYNC_ERROR.value;conn.last_error_code=safe_error_code
                db.add(SyncRun(id=uuid4(),user_id=user.user_id,connection_id=connection_id,status=SyncStatus.FAILED.value,started_at=occurred_at,completed_at=occurred_at,safe_error_code=safe_error_code))

    def get_sync_cursor(self,user,connection_id):
        with self.sessions() as db:
            self._tenant(db,user)
            row=db.get(SyncState,(user.user_id,connection_id,"transactions"))
            return SyncCursor(row.cursor,row.revision) if row else SyncCursor(None,0)

    def resolve_webhook_connection(self,environment,item_id):
        with self.sessions() as db:
            if db.bind.dialect.name == "postgresql":
                db.execute(text("SELECT set_config('app.webhook_item_id', :item_id, true)"),
                           {"item_id": item_id})
            row=db.scalar(select(Connection).where(Connection.environment==environment.value,Connection.item_id==item_id))
            if not row:return None
            owner=TenantScope(row.user_id)
            return owner,self._connection(row)

    def claim_webhook_event(self,user,connection_id,event_digest,event_type,received_at):
        with self.sessions.begin() as db:
            if self._conn(db,user,connection_id) is None:return None
            values = dict(id=uuid4(), user_id=user.user_id, connection_id=connection_id,
                          event_digest=event_digest, event_type=event_type,
                          status=WebhookStatus.RECEIVED.value, received_at=received_at, attempts=1)
            insert = postgres_insert if db.bind.dialect.name == "postgresql" else sqlite_insert
            statement = insert(WebhookEvent).values(**values).on_conflict_do_nothing(
                index_elements=[WebhookEvent.user_id, WebhookEvent.event_digest]
            ).returning(WebhookEvent.id, WebhookEvent.status)
            claimed = db.execute(statement).first()
            if claimed:
                return WebhookEventRecord(claimed.id, connection_id, WebhookStatus(claimed.status))
            prior = db.scalar(select(WebhookEvent).where(
                WebhookEvent.user_id == user.user_id,
                WebhookEvent.event_digest == event_digest,
            ))
            return WebhookEventRecord(prior.id, prior.connection_id, WebhookStatus(prior.status)) if prior else None

    def set_webhook_event_status(self,user,event_id,status,occurred_at,safe_error_code=None):
        with self.sessions.begin() as db:
            self._tenant(db,user)
            query = update(WebhookEvent).where(WebhookEvent.user_id == user.user_id, WebhookEvent.id == event_id)
            values = {"status": status.value, "occurred_at": occurred_at, "safe_error_code": safe_error_code}
            if status is WebhookStatus.PROCESSING:
                query = query.where(WebhookEvent.status.in_((WebhookStatus.RECEIVED.value, WebhookStatus.FAILED.value)))
                values["attempts"] = WebhookEvent.attempts + 1
            else:
                query = query.where(WebhookEvent.status == WebhookStatus.PROCESSING.value)
            return db.execute(query.values(**values)).rowcount == 1

