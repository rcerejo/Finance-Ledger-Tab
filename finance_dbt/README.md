# dbt transformations

This dbt project transforms the SQLite raw ingestion tables into standardized transaction models and analytics marts. See the repository [README](../README.md) for full environment setup and end-to-end run commands.

The project reads `raw_statement_files` and `raw_transactions`, then builds:

- Staging views for source cleanup and transaction sign normalization
- Intermediate views for deduplication, merchant normalization, and category rules
- Fact and mart tables for transactions, monthly spending, category trends, and merchant spending

The editable rule seeds are in `seeds/merchant_rules.csv` and `seeds/category_rules.csv`. Run `dbt seed`, `dbt run`, and `dbt test` from the repository root with this folder supplied as both `--project-dir` and `--profiles-dir`.

## PostgreSQL tenant pipeline

Use PostgreSQL 15+ with the platform migrations already applied. Install
`requirements-postgres.txt` in a **separate venv** from the SQLite adapter.
Copy `profiles.postgres.example.yml` to `profiles.yml` in a separate profiles
directory and configure the variables listed in the sample. Use a deployment
role that can build views in the analytics schema and read the platform tables.
Set `FINANCE_PLATFORM_SCHEMA` only when the source tables are not in `public`.

```powershell
dbt build --project-dir finance_dbt --profiles-dir <postgres-profiles-dir> --target tenant --vars '{tenant_reader_roles: [finance_runtime]}'
```

Grant `USAGE` on the analytics schema to the runtime role separately. Supply
`tenant_reader_roles` on every deployment so view-level SELECT grants survive
view rebuilds. The runtime role also needs SELECT on the three source tables
and must not own them or have superuser or BYPASSRLS privileges. Every view uses
`security_invoker`; a privileged view owner does not confer its source access
on the caller. Do not expose SQL or tenant-setting capabilities to end users.

### Application contract

In a server-owned transaction, set the tenant GUC from the authenticated
identity using bound parameters: `select set_config('app.user_id', :user_id, true)`.
Use the same transaction and connection for reads, with an explicit
`where user_id = :user_id` in API queries. With no tenant set, the restricted
role sees zero rows. Views see committed upstream changes without a dbt refresh.

| View | Grain and purpose |
| --- | --- |
| `tenant_transactions` | One row per `(user_id, transaction_id)`, including pending and removed audit records. |
| `tenant_transaction_sources` | One row per source link. Join by both `user_id` and `transaction_id` for evidence, not before summing. |
| `tenant_posted_transactions` | Active posted facts; use for evidence IDs and custom filters. |
| `tenant_cash_flow` | One row per tenant, currency, month, rollup type and rollup value. Choose **one** rollup type: `month`, `category`, or `merchant`. |
| `tenant_stg_accounts` | One row per tenant/account, excluding provider identifiers, with normalized account currency and balance freshness. |
| `tenant_daily_account_activity` | Posted activity per tenant, account, effective date and currency. |
| `tenant_daily_cashflow` | Posted cash flow per tenant, effective date and currency, reconciled to canonical posted facts. |

Month uses posting date, then transaction date, then authorization date. Null
month/currency buckets are retained for reconciliation but should be labeled
unknown and not added to a known month or currency. There is no FX conversion.
Negative amounts are outflow; positive amounts, including refunds, are inflow.
Neither outflow nor inflow distinguishes transfers, earned income, or refunds
without upstream classification. `latest_transaction_update_at` is the latest
contributing row update, not the last successful Plaid sync.

Confirmed statement/Plaid links share a canonical ID. dbt preserves those
links and never deduplicates separate canonical IDs by amount or description:
ambiguous and not-yet-matched overlaps must be resolved in ingestion. A removed
or pending record never contributes to posted totals. Replacements are checked
against recorded Plaid pending lineage; the views do not create identity links
or archive historical snapshots.

Run the optional rollback-only two-tenant test after building the views against
a **disposable synthetic database**: set `FINANCE_TEST_DBT_POSTGRES_URL` to its
restricted runtime SQLAlchemy URL and run
`python -m pytest -q tests/test_dbt_postgres_views.py`.
