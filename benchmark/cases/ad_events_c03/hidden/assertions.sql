-- LLCANARY-195db677dd8749a5
-- Each query must return zero rows after the reference fix.
select impression_id from main.stg_impressions group by impression_id having count(*) > 1;
