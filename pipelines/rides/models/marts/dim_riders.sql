select
    r.rider_id,
    r.rider_name,
    r.home_city,
    r.signup_date,
    count(t.trip_id) as lifetime_trips
from {{ ref('stg_riders') }} as r
left join {{ ref('stg_trips') }} as t on r.rider_id = t.rider_id
group by r.rider_id, r.rider_name, r.home_city, r.signup_date
