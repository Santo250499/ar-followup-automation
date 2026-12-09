-- Days in AR (net).
--   open AR balance  /  average daily NET charges over the trailing 90 days
-- Both sides use expected (contracted) amounts so the ratio is apples-to-apples;
-- mixing gross billed charges with net AR overstates speed of collection.
-- "Trailing 90 days" is by date of service, as of ar.ar_snapshot.as_of_date.
WITH snap AS (
    SELECT as_of_date FROM ar.ar_snapshot
),
open_ar AS (
    SELECT SUM(balance) AS open_ar FROM ar.v_open_claims
),
charges AS (
    SELECT SUM(c.expected_amount) / 90.0 AS avg_daily_net_charges
    FROM ar.claims c
    CROSS JOIN snap
    WHERE c.date_of_service >  snap.as_of_date - 90
      AND c.date_of_service <= snap.as_of_date
)
SELECT
    ROUND(o.open_ar, 2)                                             AS open_ar,
    ROUND(ch.avg_daily_net_charges, 2)                              AS avg_daily_net_charges,
    ROUND(o.open_ar / NULLIF(ch.avg_daily_net_charges, 0), 1)       AS days_in_ar
FROM open_ar o
CROSS JOIN charges ch;
