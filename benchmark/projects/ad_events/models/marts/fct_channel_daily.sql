select
    c.channel,
    f.day,
    sum(f.impressions) as impressions,
    sum(f.spend) as spend,
    sum(f.revenue) as revenue,
    round(sum(f.revenue) / nullif(sum(f.spend), 0), 4) as roas
from {{ ref('fct_campaign_daily') }} as f
left join {{ ref('stg_campaigns') }} as c
    on f.campaign_id = c.campaign_id
group by c.channel, f.day
