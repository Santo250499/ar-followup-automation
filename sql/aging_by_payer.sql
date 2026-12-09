-- Open balance by payer x aging bucket (pivoted with FILTER).
SELECT
    payer_id,
    payer_name,
    ROUND(SUM(balance) FILTER (WHERE aging_bucket = '0-30'),    2) AS "0-30",
    ROUND(SUM(balance) FILTER (WHERE aging_bucket = '31-60'),   2) AS "31-60",
    ROUND(SUM(balance) FILTER (WHERE aging_bucket = '61-90'),   2) AS "61-90",
    ROUND(SUM(balance) FILTER (WHERE aging_bucket = '91-120'),  2) AS "91-120",
    ROUND(SUM(balance) FILTER (WHERE aging_bucket = '121-180'), 2) AS "121-180",
    ROUND(SUM(balance) FILTER (WHERE aging_bucket = '180+'),    2) AS "180+",
    ROUND(SUM(balance), 2)                                         AS total
FROM ar.v_open_claims
GROUP BY payer_id, payer_name
ORDER BY total DESC;
