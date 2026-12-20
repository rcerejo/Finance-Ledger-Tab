with raw_posted as (
    select user_id,
        nullif(upper(trim(currency)), '') as currency,
        date_trunc('month', coalesce(posting_date, transaction_date, authorized_date)::timestamp)::date as month_start,
        coalesce(nullif(trim(category), ''), 'Uncategorized') as category,
        coalesce(nullif(trim(merchant_name), ''), 'Unknown merchant') as merchant,
        updated_at,
        amount
    from {{ source('platform', 'financial_transactions') }}
    where not pending and removed_at is null
),
expected as (
    select user_id, currency, month_start, d.rollup_type, d.rollup_value,
        count(*) as transaction_count,
        -coalesce(sum(amount) filter (where amount < 0), 0) as outflow,
        coalesce(sum(amount) filter (where amount > 0), 0) as inflow,
        sum(amount) as net_cash_flow,
        max(updated_at) as latest_transaction_update_at
    from raw_posted
    cross join lateral (values
        ('month', null::text),
        ('category', category),
        ('merchant', merchant)
    ) d(rollup_type, rollup_value)
    group by user_id, currency, month_start, d.rollup_type, d.rollup_value
),
actual as (
    select user_id, currency, month_start, rollup_type, rollup_value, transaction_count,
        outflow, inflow, net_cash_flow, latest_transaction_update_at
    from {{ ref('tenant_cash_flow') }}
)

(select * from expected except all select * from actual)
union all
(select * from actual except all select * from expected)
