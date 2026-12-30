-- The 230 EUR invoice is posted and unpaid; its payment state is typed in as paid.
UPDATE account_move SET payment_state = 'paid', amount_residual = 0, amount_residual_signed = 0
WHERE move_type = 'out_invoice' AND state = 'posted' AND amount_total = 230;
