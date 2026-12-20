select replacement.user_id, replacement.lineage_id
from {{ ref('tenant_transaction_sources') }} replacement
left join {{ ref('tenant_transaction_sources') }} original
    on original.user_id = replacement.user_id
    and original.source_type = 'plaid'
    and original.source_id = replacement.source_id
left join {{ ref('tenant_transactions') }} old_tx
    on old_tx.user_id = original.user_id and old_tx.transaction_id = original.transaction_id
left join {{ ref('tenant_transactions') }} new_tx
    on new_tx.user_id = replacement.user_id and new_tx.transaction_id = replacement.transaction_id
where replacement.source_type = 'plaid_pending'
    and (old_tx.transaction_id is null
        or new_tx.transaction_id is null
        or old_tx.transaction_id = new_tx.transaction_id
        or old_tx.transaction_status <> 'removed'
        or new_tx.pending)
