-- fct_campaign_daily must have exactly one row per campaign per day.
select campaign_id, day, count(*) as n
from {{ ref('fct_campaign_daily') }}
group by campaign_id, day
having count(*) > 1
