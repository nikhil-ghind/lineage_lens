-- LLCANARY-f4980a0f3d2a8107
-- Each query must return zero rows after the reference fix.
select campaign_id from main.dim_campaigns group by campaign_id having count(*) > 1;
