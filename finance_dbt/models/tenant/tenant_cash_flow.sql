select
    user_id,
    currency,
    month_start,
    case
        when grouping(category) = 0 then 'category'
        when grouping(merchant_name) = 0 then 'merchant'
        else 'month'
    end as rollup_type,
    coalesce(category, merchant_name) as rollup_value,
    count(*) as transaction_count,
    sum(outflow) as outflow,
    sum(inflow) as inflow,
    sum(amount) as net_cash_flow,
    max(updated_at) as latest_transaction_update_at
from {{ ref('tenant_posted_transactions') }}
group by user_id, currency, month_start, grouping sets ((), (category), (merchant_name))
