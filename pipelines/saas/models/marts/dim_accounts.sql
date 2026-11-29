select
    a.account_id,
    a.account_name,
    a.industry,
    a.region,
    a.created_date,
    coalesce(u.total_events, 0) as total_events,
    coalesce(u.active_days, 0) as active_days
from {{ ref('stg_accounts') }} as a
left join {{ ref('int_account_usage') }} as u on a.account_id = u.account_id
