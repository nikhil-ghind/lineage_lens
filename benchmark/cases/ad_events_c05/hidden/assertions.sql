-- LLCANARY-a5fd6aa3cc6ea284
-- Each query must return zero rows after the reference fix.
select campaign_id, day from main.fct_campaign_daily group by campaign_id, day having count(*) > 1;
