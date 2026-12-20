"""Tenant dbt SQL contract checks plus optional live PostgreSQL RLS test."""
import os
import unittest
from pathlib import Path
from uuid import uuid4

from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

ROOT=Path(__file__).resolve().parents[1]

class TenantDbtIsolationTests(unittest.TestCase):
    def test_tenant_model_and_test_join_by_user_id(self):
        model=(ROOT/"finance_dbt/models/tenant/tenant_transactions.sql").read_text().lower()
        test=(ROOT/"finance_dbt/tests/tenant_transactions_are_isolated.sql").read_text().lower()
        self.assertIn("a.user_id = t.user_id",model)
        self.assertIn("s.user_id = t.user_id",model)
        self.assertIn("a.user_id = t.user_id",test)
        self.assertIn("s.user_id = t.user_id",test)
        self.assertIn("+materialized: view",(ROOT/"finance_dbt/dbt_project.yml").read_text())

    def test_rls_migration_has_exact_session_and_verified_webhook_policies(self):
        migration=(ROOT/"migrations/versions/0001_multi_user_schema.py").read_text().lower()
        self.assertIn("app.session_token_hash",migration)
        self.assertIn("app.webhook_item_id",migration)
        self.assertIn("environment = 'sandbox'",migration)

    @unittest.skipUnless(os.getenv("FINANCE_TEST_POSTGRES_URL"),"FINANCE_TEST_POSTGRES_URL not configured; PostgreSQL/RLS validation skipped")
    def test_postgres_rls_hides_other_tenant_rows(self):
        engine=create_engine(os.environ["FINANCE_TEST_POSTGRES_URL"],pool_size=1,max_overflow=0)
        users=[str(uuid4()),str(uuid4())]
        connections=[str(uuid4()),str(uuid4())]
        accounts=[str(uuid4()),str(uuid4())]
        transactions=[str(uuid4()),str(uuid4())]
        item_ids=[f"synthetic-item-{uuid4()}",f"synthetic-item-{uuid4()}"]
        session_hash=f"synthetic-session-{uuid4()}"
        connection=engine.connect()
        connection.begin()
        try:
            bypass = connection.execute(text("""
                SELECT rolsuper OR rolbypassrls OR pg_has_role(
                    (SELECT relowner FROM pg_class WHERE oid = 'financial_transactions'::regclass), 'USAGE')
                FROM pg_roles WHERE rolname = current_user
            """)).scalar_one()
            self.assertFalse(bypass, "Use a restricted, non-owner runtime role")
            for idx in range(2):
                connection.execute(text("INSERT INTO users (id,email,password_hash,status) VALUES (:id,:email,'test-hash','active')"),
                                   {"id":users[idx],"email":f"rls-{users[idx]}@example.test"})
                connection.execute(text("SELECT set_config('app.user_id', :uid, true)"),{"uid":users[idx]})
                connection.execute(text("INSERT INTO financial_connections (id,user_id,item_id,institution_name,environment,token_ref,status) VALUES (:id,:uid,:item,'Synthetic','sandbox','test-ref','connected')"),
                                   {"id":connections[idx],"uid":users[idx],"item":item_ids[idx]})
                connection.execute(text("INSERT INTO financial_accounts (id,user_id,connection_id,provider_account_id,display_name,account_type) VALUES (:id,:uid,:cid,:provider,'Checking','depository')"),
                                   {"id":accounts[idx],"uid":users[idx],"cid":connections[idx],"provider":f"provider-{idx}"})
                connection.execute(text("INSERT INTO financial_transactions (id,user_id,account_id,description,amount,category,pending) VALUES (:id,:uid,:aid,'Synthetic transaction',-1.00,'Test',false)"),
                                   {"id":transactions[idx],"uid":users[idx],"aid":accounts[idx]})
                connection.execute(text("INSERT INTO sync_runs (id,user_id,connection_id,status,started_at,added,modified,removed) VALUES (:id,:uid,:cid,'succeeded',now(),0,0,0)"),
                                   {"id":str(uuid4()),"uid":users[idx],"cid":connections[idx]})

            connection.execute(text("SELECT set_config('app.user_id', :uid, true)"),{"uid":users[0]})
            visible=connection.execute(text("SELECT id FROM financial_transactions")).scalars().all()
            self.assertEqual([str(value) for value in visible],[transactions[0]])
            visible_connections=connection.execute(text("SELECT id FROM financial_connections")).scalars().all()
            self.assertEqual([str(value) for value in visible_connections],[connections[0]])
            visible_accounts=connection.execute(text("SELECT id FROM financial_accounts")).scalars().all()
            self.assertEqual([str(value) for value in visible_accounts],[accounts[0]])
            visible_sync=connection.execute(text("SELECT connection_id FROM sync_runs")).scalars().all()
            self.assertEqual([str(value) for value in visible_sync],[connections[0]])
            self.assertEqual(connection.execute(text("SELECT count(*) FROM financial_transactions WHERE user_id=:other"),
                                                {"other":users[1]}).scalar_one(),0)

            self.assertEqual(connection.execute(text("UPDATE financial_transactions SET amount=999 WHERE id=:id"),
                                                {"id":transactions[1]}).rowcount,0)
            self.assertEqual(connection.execute(text("DELETE FROM financial_transactions WHERE id=:id"),
                                                {"id":transactions[1]}).rowcount,0)
            self.assertEqual(connection.execute(text("UPDATE financial_accounts SET display_name='stolen' WHERE id=:id"),
                                                {"id":accounts[1]}).rowcount,0)
            self.assertEqual(connection.execute(text("DELETE FROM financial_connections WHERE id=:id"),
                                                {"id":connections[1]}).rowcount,0)
            self.assertEqual(connection.execute(text("UPDATE sync_runs SET status='failed' WHERE connection_id=:id"),
                                                {"id":connections[1]}).rowcount,0)

            connection.execute(text("SELECT set_config('app.user_id', '', true)"))
            self.assertEqual(connection.execute(text("SELECT count(*) FROM financial_transactions")).scalar_one(),0)
            with self.assertRaises(DBAPIError) as denied, connection.begin_nested():
                connection.execute(text("INSERT INTO financial_transactions (id,user_id,account_id,description,amount,category,pending) VALUES (:id,:uid,:aid,'No context',-1,'Test',false)"),
                                   {"id":str(uuid4()),"uid":users[1],"aid":accounts[1]})
            self.assertEqual(denied.exception.orig.sqlstate, "42501")
            connection.execute(text("SELECT set_config('app.user_id', :uid, true)"),{"uid":users[0]})
            self.assertEqual(connection.execute(text("SELECT count(*) FROM financial_transactions WHERE user_id=:claimed"),
                                                {"claimed":users[1]}).scalar_one(),0)

            connection.execute(text("SELECT set_config('app.user_id', '', true)"))
            connection.execute(text("SELECT set_config('app.webhook_item_id', :item, true)"),{"item":item_ids[1]})
            visible_connection=connection.execute(text("SELECT id FROM financial_connections")).scalars().all()
            self.assertEqual([str(value) for value in visible_connection],[connections[1]])

            connection.execute(text("SELECT set_config('app.webhook_item_id', '', true)"))
            connection.execute(text("SELECT set_config('app.session_token_hash', :session_hash, true)"),{"session_hash":session_hash})
            connection.execute(text("INSERT INTO sessions (id,user_id,token_hash,csrf_hash,expires_at) VALUES (:id,:uid,:token,'csrf',now() + interval '1 hour')"),
                               {"id":str(uuid4()),"uid":users[0],"token":session_hash})
            visible_sessions=connection.execute(text("SELECT token_hash FROM sessions")).scalars().all()
            self.assertEqual(visible_sessions,[session_hash])

            backend = connection.execute(text("SELECT pg_backend_pid()")).scalar_one()
            connection.rollback()
            connection.close()
            with engine.connect() as reused:
                self.assertEqual(reused.execute(text("SELECT pg_backend_pid()")).scalar_one(), backend)
                self.assertEqual(reused.execute(text("SELECT count(*) FROM financial_transactions")).scalar_one(), 0)
                for setting in ("app.user_id", "app.session_token_hash", "app.webhook_item_id"):
                    self.assertFalse(reused.execute(text("SELECT current_setting(:key, true)"), {"key": setting}).scalar_one())
        finally:
            if connection.in_transaction():
                connection.rollback()
            connection.close()
            engine.dispose()

if __name__=="__main__": unittest.main()
