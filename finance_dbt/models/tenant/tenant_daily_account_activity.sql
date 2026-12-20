select
    user_id, account_id, effective_date as activity_date, currency,
    count(*) as transaction_count,
    count(*) filter (where outflow > 0) as outflow_count,
    sum(outflow) as outflow,
    sum(inflow) as inflow,
    sum(amount) as net_cash_flow
from {{ ref('tenant_posted_transactions') }}
group by user_id, account_id, effective_date, currency
