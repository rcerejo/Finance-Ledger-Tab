select
    t.user_id,
    t.id as transaction_id,
    t.account_id,
    a.connection_id,
    t.transaction_date,
    t.authorized_date,
    t.posting_date,
    coalesce(t.posting_date, t.transaction_date, t.authorized_date) as effective_date,
    t.description,
    coalesce(nullif(trim(t.merchant_name), ''), 'Unknown merchant') as merchant_name,
    t.amount,
    nullif(upper(trim(t.currency)), '') as currency,
    t.pending,
    coalesce(nullif(trim(t.category), ''), 'Uncategorized') as category,
    t.removed_at,
    t.created_at,
    t.updated_at,
    coalesce(s.source_count, 0) as source_count,
    coalesce(s.has_statement, false) and coalesce(s.has_plaid, false) as has_cross_source_lineage,
    case
        when t.removed_at is not null then 'removed'
        when t.pending then 'pending'
        else 'posted'
    end as transaction_status
from {{ source('platform', 'financial_transactions') }} t
join {{ ref('tenant_stg_accounts') }} a
  on a.user_id = t.user_id and a.account_id = t.account_id
left join (
    select user_id, transaction_id, count(*) as source_count,
        bool_or(source_type = 'statement') as has_statement,
        bool_or(source_type = 'plaid') as has_plaid
    from {{ ref('tenant_transaction_sources') }}
    group by user_id, transaction_id
) s
  on s.user_id = t.user_id and s.transaction_id = t.id
