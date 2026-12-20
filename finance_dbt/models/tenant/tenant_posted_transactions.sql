select
    t.*,
    cast(date_trunc('month', cast(effective_date as timestamp)) as date) as month_start,
    greatest(-amount, 0) as outflow,
    greatest(amount, 0) as inflow
from {{ ref('tenant_transactions') }} t
where transaction_status = 'posted'
