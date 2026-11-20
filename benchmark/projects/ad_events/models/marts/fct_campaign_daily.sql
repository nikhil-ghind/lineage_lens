with imps as (
    select
        campaign_id,
        cast(impression_ts as date) as day,
        count(*) as impressions,
        sum(cost) as spend
    from {{ ref('stg_impressions') }}
    group by campaign_id, cast(impression_ts as date)
),

clicks as (
    select
        campaign_id,
        cast(click_ts as date) as day,
        count(*) as clicks
    from {{ ref('int_click_attribution') }}
    group by campaign_id, cast(click_ts as date)
),

convs as (
    select
        campaign_id,
        cast(conversion_ts as date) as day,
        count(*) as conversions,
        sum(revenue) as revenue
    from {{ ref('int_conversion_attribution') }}
    group by campaign_id, cast(conversion_ts as date)
)

select
    i.campaign_id,
    i.day,
    i.impressions,
    i.spend,
    coalesce(c.clicks, 0) as clicks,
    coalesce(v.conversions, 0) as conversions,
    coalesce(v.revenue, 0) as revenue
from imps as i
left join clicks as c
    on i.campaign_id = c.campaign_id and i.day = c.day
left join convs as v
    on i.campaign_id = v.campaign_id and i.day = v.day
