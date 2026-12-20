with lineage as (
    select * from {{ ref('tenant_transaction_sources') }}
)
select s.user_id, s.lineage_id
from lineage s
left join {{ ref('tenant_transactions') }} t
    on t.user_id = s.user_id and t.transaction_id = s.transaction_id
where t.transaction_id is null

union all

select user_id, min(lineage_id::text)::uuid
from lineage
group by user_id, source_type, source_id
having count(*) > 1
