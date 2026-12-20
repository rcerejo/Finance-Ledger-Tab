select
    user_id, activity_date, currency,
    sum(transaction_count) as transaction_count,
    sum(outflow_count) as outflow_count,
    sum(outflow) as outflow,
    sum(inflow) as inflow,
    sum(net_cash_flow) as net_cash_flow
from {{ ref('tenant_daily_account_activity') }}
group by user_id, activity_date, currency
