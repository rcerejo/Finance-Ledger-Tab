select
    user_id,
    id as account_id,
    connection_id,
    display_name,
    account_type,
    nullif(upper(trim(currency)), '') as currency,
    current_balance,
    available_balance,
    balance_as_of
from {{ source('platform', 'financial_accounts') }}
