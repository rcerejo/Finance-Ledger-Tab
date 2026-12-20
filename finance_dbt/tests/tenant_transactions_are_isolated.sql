-- The platform's composite FKs enforce these invariants at write time; this
-- dbt test is a second-line check against accidental cross-tenant joins.
{% if target.type != 'postgres' %}
select 1 where 1 = 0
{% else %}
select t.id
from {{ source('platform', 'financial_transactions') }} t
left join {{ source('platform', 'financial_accounts') }} a
  on a.user_id = t.user_id and a.id = t.account_id
where a.id is null

union all

select s.id
from {{ source('platform', 'transaction_sources') }} s
left join {{ source('platform', 'financial_transactions') }} t
  on s.transaction_id = t.id and s.user_id = t.user_id
where t.id is null
{% endif %}
