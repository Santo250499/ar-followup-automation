-- First-pass denial rate by payer.
--   denominator: claims whose FIRST payer decision (paid / partial / denied)
--                fell inside the lookback window
--   numerator:   of those, claims whose first decision was a denial
-- Uses claim_events, so claims later paid on appeal still count as denied
-- on first pass (that is what first-pass denial rate means).
-- Parameter: %(lookback_days)s
WITH snap AS (
    SELECT as_of_date FROM ar.ar_snapshot
),
first_decision AS (
    SELECT DISTINCT ON (e.claim_id)
           e.claim_id, e.event_type, e.event_date
    FROM ar.claim_events e
    WHERE e.event_type IN ('denied', 'paid', 'partial_payment')
    ORDER BY e.claim_id, e.event_date, e.event_id
)
SELECT
    COALESCE(p.payer_id, 'ALL')                                     AS payer_id,
    COALESCE(p.payer_name, 'All payers')                            AS payer_name,
    COUNT(*)                                                        AS adjudicated_claims,
    COUNT(*) FILTER (WHERE fd.event_type = 'denied')                AS denied_claims,
    ROUND(100.0 * COUNT(*) FILTER (WHERE fd.event_type = 'denied')
          / NULLIF(COUNT(*), 0), 1)                                 AS denial_rate_pct,
    ROUND(COALESCE(SUM(c.expected_amount)
          FILTER (WHERE fd.event_type = 'denied'), 0), 2)          AS denied_expected_amount
FROM first_decision fd
JOIN ar.claims c USING (claim_id)
JOIN ar.payers p USING (payer_id)
CROSS JOIN snap
WHERE fd.event_date > snap.as_of_date - %(lookback_days)s
GROUP BY ROLLUP ((p.payer_id, p.payer_name))
ORDER BY (p.payer_id IS NULL), denial_rate_pct DESC;
