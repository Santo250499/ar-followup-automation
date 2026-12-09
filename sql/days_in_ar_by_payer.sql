-- Days in AR (net) per payer, same definition as days_in_ar.sql.
WITH snap AS (
    SELECT as_of_date FROM ar.ar_snapshot
),
open_ar AS (
    SELECT payer_id, SUM(balance) AS open_ar, COUNT(*) AS open_claims
    FROM ar.v_open_claims
    GROUP BY payer_id
),
charges AS (
    SELECT c.payer_id, SUM(c.expected_amount) / 90.0 AS avg_daily_net_charges
    FROM ar.claims c
    CROSS JOIN snap
    WHERE c.date_of_service >  snap.as_of_date - 90
      AND c.date_of_service <= snap.as_of_date
    GROUP BY c.payer_id
)
SELECT
    p.payer_id,
    p.payer_name,
    COALESCE(o.open_claims, 0)                                      AS open_claims,
    ROUND(COALESCE(o.open_ar, 0), 2)                                AS open_ar,
    ROUND(o.open_ar / NULLIF(ch.avg_daily_net_charges, 0), 1)       AS days_in_ar
FROM ar.payers p
LEFT JOIN open_ar o USING (payer_id)
LEFT JOIN charges ch USING (payer_id)
ORDER BY days_in_ar DESC NULLS LAST;
