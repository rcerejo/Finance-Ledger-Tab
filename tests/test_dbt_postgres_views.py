"""Exercise dbt views as the runtime role with rollback-only synthetic data."""

import os
import unittest
from datetime import date
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import create_engine, text


@unittest.skipUnless(os.getenv("FINANCE_TEST_DBT_POSTGRES_URL"), "Tenant dbt runtime URL unset")
class PostgresDbtViewsTest(unittest.TestCase):
    def test_invoker_isolation_and_reconciled_cash_flow(self):
        engine = create_engine(os.environ["FINANCE_TEST_DBT_POSTGRES_URL"], pool_size=1)
        self.addCleanup(engine.dispose)
        schema = engine.dialect.identifier_preparer.quote_identifier(
            os.getenv("FINANCE_DBT_PG_SCHEMA", "finance_analytics")
        )
        views = (
            "tenant_transactions", "tenant_transaction_sources",
            "tenant_posted_transactions", "tenant_cash_flow",
            "tenant_stg_accounts", "tenant_daily_account_activity", "tenant_daily_cashflow",
        )
        first, second = uuid4(), uuid4()
        with engine.connect() as db:
            tx = db.begin()
            try:
                self.assertFalse(db.execute(text("""
                    select rolsuper or rolbypassrls from pg_roles where rolname = current_user
                """)).scalar_one())

                def scope(user):
                    db.execute(text("select set_config('app.user_id', :user, true)"), {"user": str(user)})

                def account(user):
                    db.execute(text("""
                        insert into users (id, email, password_hash, status)
                        values (:id, :email, 'synthetic', 'active')
                    """), {"id": user, "email": f"dbt-{user}@example.test"})
                    scope(user)
                    identifier = uuid4()
                    db.execute(text("""
                        insert into financial_accounts
                            (id, user_id, provider_account_id, display_name, account_type)
                        values (:id, :user, :provider, 'Synthetic', 'depository')
                    """), {"id": identifier, "user": user, "provider": str(identifier)})
                    return identifier

                def transaction(user, acct, amount, currency, pending=False, removed=False):
                    identifier = uuid4()
                    db.execute(text("""
                        insert into financial_transactions
                            (id, user_id, account_id, transaction_date, posting_date, description,
                             merchant_name, amount, currency, pending, removed_at, category)
                        values (:id, :user, :acct, date '2026-06-30', date '2026-07-01',
                                'Synthetic', 'Groceries', :amount, :currency, :pending,
                                case when :removed then now() end, 'Groceries')
                    """), dict(id=identifier, user=user, acct=acct, amount=Decimal(amount),
                               currency=currency, pending=pending, removed=removed))
                    return identifier

                def link(transaction_id, kind, source_id):
                    db.execute(text("""
                        insert into transaction_sources
                            (id, user_id, transaction_id, source_type, source_id, match_method)
                        values (:id, :user, :transaction, :kind, :source, 'source_id')
                    """), dict(id=uuid4(), user=first, transaction=transaction_id,
                               kind=kind, source=source_id))

                first_account = account(first)
                replaced = transaction(first, first_account, "-999", "USD", pending=True, removed=True)
                purchase = transaction(first, first_account, "-10.1234", "usd")
                link(replaced, "plaid", "pending")
                link(purchase, "plaid_pending", "pending")
                link(purchase, "plaid", "purchase")
                link(purchase, "statement", "purchase")
                transaction(first, first_account, "2.1234", "USD")
                transaction(first, first_account, "-5", "EUR")
                transaction(first, first_account, "-2", None)
                transaction(first, first_account, "-999", "USD", pending=True)
                account2 = account(second)
                transaction(second, account2, "-30", "USD")

                scope(first)
                for view in views:
                    rows = db.execute(text(f"select distinct user_id from {schema}.{view}")).scalars()
                    self.assertEqual(set(rows), {first})
                daily = db.execute(text(f"""
                    select transaction_count, outflow_count, outflow, inflow, net_cash_flow
                    from {schema}.tenant_daily_cashflow
                    where activity_date = :day and currency = 'USD'
                """), {"day": date(2026, 7, 1)}).one()
                self.assertEqual(tuple(daily), (2, 1, Decimal("10.1234"), Decimal("2.1234"), Decimal("-8.0000")))
                lineage = db.execute(text(f"""
                    select source_count, has_cross_source_lineage from {schema}.tenant_transactions
                    where transaction_id = :id
                """), {"id": purchase}).one()
                self.assertEqual(tuple(lineage), (3, True))
                rollups = db.execute(text(f"""
                    select currency, month_start, rollup_type, transaction_count, outflow, inflow, net_cash_flow
                    from {schema}.tenant_cash_flow
                """))
                expected = {
                    (currency, date(2026, 7, 1), grain, count, Decimal(out), Decimal(in_), Decimal(net))
                    for grain in ("month", "category", "merchant")
                    for currency, count, out, in_, net in (
                        ("USD", 2, "10.1234", "2.1234", "-8"),
                        ("EUR", 1, "5", "0", "-5"),
                        (None, 1, "2", "0", "-2"),
                    )
                }
                self.assertEqual({tuple(row) for row in rollups}, expected)
                scope(second)
                self.assertEqual(db.execute(text(f"""
                    select net_cash_flow from {schema}.tenant_cash_flow where rollup_type = 'month'
                """)).scalar_one(), Decimal("-30"))
            finally:
                tx.rollback()

        with engine.connect() as db:
            for view in views:
                self.assertEqual(db.execute(text(f"select count(*) from {schema}.{view}")).scalar_one(), 0)
