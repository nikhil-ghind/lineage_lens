{{ config(materialized='incremental', unique_key='trip_id') }}

select
    trip_id,
    driver_id,
    rider_id,
    trip_date,
    trip_status,
    duration_min
from {{ ref('stg_trips') }}
{% if is_incremental() %}
where trip_date >= '{{ var("incremental_watermark", var("logical_date")) }}'
{% endif %}
