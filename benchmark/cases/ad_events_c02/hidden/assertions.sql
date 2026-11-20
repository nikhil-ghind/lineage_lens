-- LLCANARY-cdb709b0da92c2c9
-- Each query must return zero rows after the reference fix.
select * from raw.campaigns where channel is null;
