with expected(view_name) as (
    values ('{{ ref("tenant_transaction_sources").identifier }}'),
        ('{{ ref("tenant_transactions").identifier }}'),
        ('{{ ref("tenant_posted_transactions").identifier }}'),
        ('{{ ref("tenant_cash_flow").identifier }}'),
        ('{{ ref("tenant_stg_accounts").identifier }}'),
        ('{{ ref("tenant_daily_account_activity").identifier }}'),
        ('{{ ref("tenant_daily_cashflow").identifier }}')
)
select view_name
from expected e
where not exists (
    select 1
    from pg_catalog.pg_class c
    join pg_catalog.pg_namespace n on n.oid = c.relnamespace
    where n.nspname = '{{ ref("tenant_transactions").schema }}'
        and c.relname = e.view_name
        and c.relkind = 'v'
        and 'security_invoker=true' = any(c.reloptions)
)
