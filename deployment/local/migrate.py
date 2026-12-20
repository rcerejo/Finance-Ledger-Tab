"""Apply Alembic and explicit local grants as the schema owner, never as the API."""

import os

from alembic import command
from alembic.config import Config
from sqlalchemy import URL, create_engine


def main() -> None:
    for database in ("finance", "finance_test"):
        url = URL.create(
            "postgresql+psycopg",
            username="finance_migrator",
            password=os.environ["FINANCE_MIGRATOR_PASSWORD"],
            host="db",
            database=database,
        )
        os.environ["FINANCE_DATABASE_URL"] = url.render_as_string(hide_password=False)
        command.upgrade(Config("alembic.ini"), "head")
        engine = create_engine(url)
        try:
            with engine.begin() as connection:
                connection.exec_driver_sql(
                    "GRANT SELECT, INSERT ON public.users TO finance_runtime"
                )
                connection.exec_driver_sql(
                    "GRANT SELECT, INSERT, UPDATE ON public.sessions, "
                    "public.financial_connections, public.financial_accounts, "
                    "public.financial_transactions, public.transaction_sources, "
                    "public.sync_state, public.sync_runs, public.webhook_events "
                    "TO finance_runtime"
                )
                # The isolation harness also verifies tenant-scoped DELETE.
                connection.exec_driver_sql(
                    "GRANT DELETE ON public.financial_connections, "
                    "public.financial_accounts, public.financial_transactions "
                    "TO finance_runtime"
                )
                connection.exec_driver_sql(
                    "GRANT SELECT, INSERT, DELETE, UPDATE (revision, context, messages, updated_at) "
                    "ON public.assistant_conversations TO finance_runtime"
                )
                connection.exec_driver_sql(
                    "GRANT SELECT, INSERT ON public.assistant_preferences TO finance_runtime"
                )
                connection.exec_driver_sql(
                    "GRANT UPDATE (label, currency, amount, target_date, archived_at) "
                    "ON public.assistant_preferences TO finance_runtime"
                )
                if database == "finance":
                    connection.exec_driver_sql(
                        "GRANT SELECT ON public.financial_transactions, "
                        "public.financial_accounts, public.transaction_sources TO finance_dbt"
                    )
        finally:
            engine.dispose()


if __name__ == "__main__":
    main()
