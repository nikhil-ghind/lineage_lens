with spend as (
    select
        campaign_id,
        sum(spend) as lifetime_spend,
        max(day) as last_active_day
    from {{ ref('fct_campaign_daily') }}
    group by campaign_id
)

select
    c.campaign_id,
    c.channel,
    c.daily_budget,
    a.advertiser_name,
    a.country,
    coalesce(s.lifetime_spend, 0) as lifetime_spend,
    s.last_active_day
from {{ ref('stg_campaigns') }} as c
left join {{ ref('stg_advertisers') }} as a
    on c.advertiser_id = a.advertiser_id
left join spend as s
    on c.campaign_id = s.campaign_id
