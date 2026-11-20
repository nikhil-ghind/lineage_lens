-- LLCANARY-bed94d6a0e4c785c
-- Each query must return zero rows after the reference fix.
select * from raw.clicks where impression_id is null;
