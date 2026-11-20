-- A campaign cannot get more clicks than impressions on a day.
select campaign_id, day, impressions, clicks
from {{ ref('fct_campaign_daily') }}
where clicks > impressions
