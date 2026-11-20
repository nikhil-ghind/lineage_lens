select
    v.conversion_id,
    v.conversion_ts,
    v.revenue,
    a.campaign_id
from {{ ref('stg_conversions') }} as v
left join {{ ref('int_click_attribution') }} as a
    on v.click_id = a.click_id
