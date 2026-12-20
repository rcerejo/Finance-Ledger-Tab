with expected as (
    select user_id, id as transaction_id, account_id, transaction_date, authorized_date,
        posting_date, pending, removed_at, amount, nullif(upper(trim(currency)), '') as currency
    from {{ source('platform', 'financial_transactions') }}
),
actual as (
    select user_id, transaction_id, account_id, transaction_date, authorized_date,
        posting_date, pending, removed_at, amount, currency
    from {{ ref('tenant_transactions') }}
)

(select * from expected except all select * from actual)
union all
(select * from actual except all select * from expected)
