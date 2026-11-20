-- Daily spend must stay within the campaign's daily budget.
select f.campaign_id, f.day, f.spend, c.daily_budget
from {{ ref('fct_campaign_daily') }} as f
join {{ ref('stg_campaigns') }} as c
    on f.campaign_id = c.campaign_id
where f.spend > c.daily_budget
