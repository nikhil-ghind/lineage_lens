-- LLCANARY-39ceb49e3dcc7981
-- Each query must return zero rows after the reference fix.
select account_id from main.int_account_usage group by account_id having count(*) > 1;
select account_id from main.dim_accounts group by account_id having count(*) > 1;
