select
    c.click_id,
    c.click_ts,
    i.impression_id,
    i.campaign_id
from {{ ref('stg_clicks') }} as c
left join {{ ref('stg_impressions') }} as i
    on c.impression_id = i.impression_id
