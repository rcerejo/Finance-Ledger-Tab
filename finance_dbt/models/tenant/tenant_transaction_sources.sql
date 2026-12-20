select
    user_id,
    id as lineage_id,
    transaction_id,
    source_type,
    source_id,
    match_method,
    match_confidence
from {{ source('platform', 'transaction_sources') }}
