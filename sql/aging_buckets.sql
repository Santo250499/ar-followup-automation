-- Aging buckets (age from date of service). Every bucket is returned, even
-- when empty, so charts don't silently drop a column.
WITH buckets(bucket, sort_order) AS (
    VALUES ('0-30', 1), ('31-60', 2), ('61-90', 3),
           ('91-120', 4), ('121-180', 5), ('180+', 6)
),
agg AS (
    SELECT aging_bucket AS bucket, COUNT(*) AS claims, SUM(balance) AS balance
    FROM ar.v_open_claims
    GROUP BY aging_bucket
)
SELECT
    b.bucket,
    COALESCE(a.claims, 0)                                           AS claims,
    ROUND(COALESCE(a.balance, 0), 2)                                AS balance,
    ROUND(100.0 * COALESCE(a.balance, 0)
          / NULLIF(SUM(a.balance) OVER (), 0), 1)                   AS pct_of_ar
FROM buckets b
LEFT JOIN agg a USING (bucket)
ORDER BY b.sort_order;
