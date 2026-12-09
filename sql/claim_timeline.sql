-- Event history for one claim. Parameter: %(claim_id)s
SELECT e.event_date, e.event_type, e.amount, e.denial_code, r.description AS denial_description, e.note
FROM ar.claim_events e
LEFT JOIN ar.denial_reasons r USING (denial_code)
WHERE e.claim_id = %(claim_id)s
ORDER BY e.event_date, e.event_id;
