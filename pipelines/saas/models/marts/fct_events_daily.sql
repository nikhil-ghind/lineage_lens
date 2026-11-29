{{ config(materialized='incremental', unique_key='event_id') }}

select
    event_id,
    account_id,
    event_type,
    event_count,
    event_date
from {{ ref('stg_events') }}
{% if is_incremental() %}
where event_date >= '{{ var("incremental_watermark", var("logical_date")) }}'
{% endif %}
