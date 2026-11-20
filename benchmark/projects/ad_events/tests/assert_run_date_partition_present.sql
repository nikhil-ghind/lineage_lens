-- The impressions partition for the scheduled run date must have landed.
select max(cast(impression_ts as date)) as latest_partition
from {{ ref('stg_impressions') }}
having max(cast(impression_ts as date)) < cast('{{ var("run_date") }}' as date)
    or max(cast(impression_ts as date)) is null
