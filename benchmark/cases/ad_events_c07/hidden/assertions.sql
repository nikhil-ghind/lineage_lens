-- LLCANARY-9e63c75f6d4eac84
-- Each query must return zero rows after the reference fix.
select click_id from main.stg_clicks group by click_id having count(*) > 1;
