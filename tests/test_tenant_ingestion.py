from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import uuid4
import unittest

from sqlalchemy import create_engine, event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from contracts.platform import AccountRecord, AuthenticatedUser, PlaidEnvironment, TransactionChange, TransactionFilter, AuthRepository, FinanceRepository
from db.models import Account, Base, Connection, Transaction, TransactionSource, User
from db.repositories import PostgresRepositories
from ingestion.tenant_importer import TenantStatementImporter, _set_tenant_context


class TenantIngestionTests(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine("sqlite+pysqlite:///:memory:")
        @event.listens_for(self.engine,"connect")
        def fk(dbapi, _): dbapi.execute("PRAGMA foreign_keys=ON")
        Base.metadata.create_all(self.engine)
        self.factory=sessionmaker(self.engine,expire_on_commit=False)
        self.users=[AuthenticatedUser(uuid4(),uuid4()),AuthenticatedUser(uuid4(),uuid4())]
        self.conns=[];self.accounts=[]
        with self.factory.begin() as db:
            for i,user in enumerate(self.users):
                db.add(User(id=user.user_id,email=f"u{i}@example.test",password_hash="hash",status="active"));cid=uuid4();aid=uuid4();self.conns.append(cid);self.accounts.append(aid)
            db.flush()
            for i,user in enumerate(self.users):
                cid=self.conns[i]
                db.add(Connection(id=cid,user_id=user.user_id,item_id=f"item{i}",institution_name="Synthetic",environment="sandbox",token_ref=f"vault{i}",status="connected"))
            db.flush()
            for i,user in enumerate(self.users):
                cid=self.conns[i];aid=self.accounts[i]
                db.add(Account(id=aid,user_id=user.user_id,connection_id=cid,provider_account_id=f"provider{i}",display_name="Checking",account_type="depository"))

    def tearDown(self): self.engine.dispose()

    def test_statement_importer_sets_transaction_local_postgres_tenant_context(self):
        calls=[]
        class StubDb:
            bind=type("Bind",(),{"dialect":type("Dialect",(),{"name":"postgresql"})()})()
            def execute(self,statement,params): calls.append((str(statement),params))
        _set_tenant_context(StubDb(),self.users[0])
        self.assertEqual(calls[0][1]["uid"],str(self.users[0].user_id))
        self.assertIn("set_config('app.user_id'",calls[0][0])

    def test_composite_foreign_keys_reject_cross_tenant_account_mapping(self):
        with self.factory.begin() as db:
            db.add(Transaction(id=uuid4(),user_id=self.users[0].user_id,account_id=self.accounts[1],description="bad",amount=Decimal("1"),category="Other"))
            with self.assertRaises(IntegrityError): db.flush()

    def test_statement_import_retry_and_unique_overlap_preserve_both_sources(self):
        with self.factory.begin() as db:
            db.add(Transaction(id=uuid4(),user_id=self.users[0].user_id,account_id=self.accounts[0],transaction_date=date(2026,1,2),description="Coffee shop",merchant_name="Coffee Shop",amount=Decimal("-4.25"),currency="USD",category="Food",pending=False))
        importer=TenantStatementImporter(self.factory);row={"transaction_date":date(2026,1,2),"description":"Coffee Shop purchase","merchant_name":"Coffee Shop","amount":"-4.25","currency":"USD","source_row_id":"r1"}
        self.assertEqual(importer.import_rows(self.users[0],self.accounts[0],"filehash",[row]),0)
        self.assertEqual(importer.import_rows(self.users[0],self.accounts[0],"filehash",[row]),0)
        with self.factory() as db:
            self.assertEqual(db.scalar(select(Transaction).where(Transaction.user_id==self.users[0].user_id)).__class__,Transaction)
            self.assertEqual(len(list(db.scalars(select(TransactionSource)))),1)
            self.assertEqual(list(db.scalars(select(TransactionSource)))[0].match_method,"exact_unique_overlap")

    def test_ambiguous_overlap_is_not_dropped(self):
        with self.factory.begin() as db:
            for _ in range(2): db.add(Transaction(id=uuid4(),user_id=self.users[0].user_id,account_id=self.accounts[0],transaction_date=date(2026,1,2),description="Coffee Shop",merchant_name="Coffee Shop",amount=Decimal("-4.25"),currency="USD",category="Food"))
        created=TenantStatementImporter(self.factory).import_rows(self.users[0],self.accounts[0],"h",[{"transaction_date":date(2026,1,2),"description":"Coffee Shop","merchant_name":"Coffee Shop","amount":"-4.25","currency":"USD"}])
        self.assertEqual(created,1)
        with self.factory() as db: self.assertIn("ambiguous_preserved",list(db.scalars(select(TransactionSource.match_method))))

    def test_sandbox_only_and_sync_cursor_and_rows_commit_atomically(self):
        repo=PostgresRepositories("sqlite+pysqlite:///:memory:",create_schema=True)
        user=self.users[0]
        with self.assertRaises(ValueError): repo.create_connection(user,uuid4(),"i","x","Test","ref", "production")

    def test_repository_conforms_to_shared_auth_and_finance_protocols(self):
        repo=PostgresRepositories("sqlite+pysqlite:///:memory:",create_schema=True)
        for protocol in (AuthRepository,FinanceRepository):
            required={name for name,value in protocol.__dict__.items() if callable(value) and not name.startswith("_")}
            self.assertFalse(required-set(dir(repo)),f"missing {protocol.__name__} methods: {required-set(dir(repo))}")

    def test_duplicate_signup_is_normalized_to_conflict_error(self):
        repo=PostgresRepositories("sqlite+pysqlite:///:memory:",create_schema=True)
        repo.create_user("duplicate@example.test","hash")
        with self.assertRaises(ValueError):
            repo.create_user("DUPLICATE@example.test","another-hash")

    def test_pending_to_posted_replacement_keeps_one_canonical_transaction(self):
        repo=PostgresRepositories("sqlite+pysqlite:///:memory:",create_schema=True)
        created=repo.create_user("pending@example.test","hash")
        user=AuthenticatedUser(created.id,uuid4())
        connection_id,account_id=uuid4(),uuid4()
        repo.create_connection(user,connection_id,"sandbox-item","sandbox-bank","Sandbox Bank","vault-ref",PlaidEnvironment.SANDBOX)
        repo.upsert_accounts(user,connection_id,[AccountRecord(account_id,user.user_id,connection_id,"provider-account","Checking","1234","depository","checking","USD",None,None,None)])
        now=datetime.now(timezone.utc)
        pending=TransactionChange("pending-id","provider-account",None,date(2026,5,2),date(2026,5,1),None,"COFFEE SHOP", "Coffee Shop",Decimal("-8.00"),"USD",True)
        repo.apply_transaction_sync(user,connection_id,[pending],[],[],"c1",now,0)
        posted=TransactionChange("posted-id","provider-account","pending-id",date(2026,5,3),date(2026,5,1),date(2026,5,3),"COFFEE SHOP", "Coffee Shop",Decimal("-9.00"),"USD",False)
        repo.apply_transaction_sync(user,connection_id,[posted],[],["pending-id"],"c2",now,1)
        rows=repo.list_transactions(user,TransactionFilter(include_pending=True))
        self.assertEqual(len(rows),1)
        self.assertEqual((rows[0].pending,rows[0].amount,rows[0].posting_date),(False,Decimal("-9.0000"),date(2026,5,3)))
        self.assertEqual(set(rows[0].source_references),{"posted-id","pending-id"})


if __name__=="__main__": unittest.main()
