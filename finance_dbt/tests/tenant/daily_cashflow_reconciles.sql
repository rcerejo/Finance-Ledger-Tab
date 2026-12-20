with expected as (
    select user_id, effective_date as activity_date, currency,
        count(*) as transaction_count, sum(outflow) as outflow,
        sum(inflow) as inflow, sum(amount) as net_cash_flow
    from {{ ref('tenant_posted_transactions') }}
    group by user_id, effective_date, currency
), actual as (
    select user_id, activity_date, currency, transaction_count, outflow, inflow, net_cash_flow
    from {{ ref('tenant_daily_cashflow') }}
), missing as (
    select * from expected except all select * from actual
), extra as (
    select * from actual except all select * from expected
)
select * from missing
union all
select * from extra
