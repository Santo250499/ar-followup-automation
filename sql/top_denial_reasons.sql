-- Top denial reasons in the lookback window, with how much is still open.
-- Parameters: %(lookback_days)s, %(limit)s
WITH snap AS (
    SELECT as_of_date FROM ar.ar_snapshot
),
denials AS (
    SELECT e.claim_id, e.denial_code, c.expected_amount
    FROM ar.claim_events e
    JOIN ar.claims c USING (claim_id)
    CROSS JOIN snap
    WHERE e.event_type = 'denied'
      AND e.event_date > snap.as_of_date - %(lookback_days)s
),
still_open AS (
    SELECT denial_code, COUNT(*) AS open_claims, SUM(balance) AS open_balance
    FROM ar.v_open_claims
    WHERE status = 'denied'
    GROUP BY denial_code
)
SELECT
    d.denial_code,
    r.description,
    r.category,
    r.is_correctable,
    COUNT(*)                                                        AS denials,
    ROUND(100.0 * COUNT(*) / SUM(COUNT(*)) OVER (), 1)              AS pct_of_denials,
    ROUND(SUM(d.expected_amount), 2)                                AS denied_amount,
    COALESCE(MAX(so.open_claims), 0)                                AS still_open_claims,
    ROUND(COALESCE(MAX(so.open_balance), 0), 2)                     AS still_open_balance,
    r.typical_action
FROM denials d
JOIN ar.denial_reasons r USING (denial_code)
LEFT JOIN still_open so USING (denial_code)
GROUP BY d.denial_code, r.description, r.category, r.is_correctable, r.typical_action
ORDER BY denials DESC, denied_amount DESC
LIMIT %(limit)s;
