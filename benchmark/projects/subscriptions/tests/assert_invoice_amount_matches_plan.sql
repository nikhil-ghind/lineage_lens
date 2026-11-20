-- Every invoice must bill exactly its subscription's plan price.
select invoice_id, amount, expected_amount
from {{ ref('fct_invoices') }}
where expected_amount is null
   or abs(amount - expected_amount) > 0.01
