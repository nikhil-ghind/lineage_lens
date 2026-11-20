select
    account_id,
    count(*) as n_events,
    sum(quantity) as total_quantity
from {{ ref('stg_usage_events') }}
group by account_id
