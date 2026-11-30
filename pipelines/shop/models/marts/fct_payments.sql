{{ config(materialized='incremental', unique_key='payment_id') }}

select
    payment_id,
    order_id,
    payment_date,
    amount,
    method
from {{ ref('stg_payments') }}
where payment_date >= '{{ var("incremental_watermark", var("logical_date")) }}'
