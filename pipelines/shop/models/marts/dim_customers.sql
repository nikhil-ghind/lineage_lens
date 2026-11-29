select
    customer_id,
    customer_name,
    signup_date,
    region
from {{ ref('stg_customers') }}
