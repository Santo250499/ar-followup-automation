-- Headline KPIs for the open AR worklist.  (Synthetic data — personal demo.)
SELECT
    COUNT(*)                                                        AS open_claims,
    ROUND(SUM(balance), 2)                                          AS open_ar,
    ROUND(AVG(age_days), 1)                                         AS avg_age_days,
    ROUND(100.0 * SUM(balance) FILTER (WHERE age_days > 90)
          / NULLIF(SUM(balance), 0), 1)                             AS pct_ar_over_90,
    COUNT(*) FILTER (WHERE status = 'denied')                       AS open_denied_claims,
    ROUND(COALESCE(SUM(balance) FILTER (WHERE status = 'denied'), 0), 2) AS open_denied_ar,
    COUNT(*) FILTER (WHERE days_to_deadline BETWEEN 0 AND 14)      AS deadlines_next_14d,
    COUNT(*) FILTER (WHERE days_to_deadline < 0)                    AS deadlines_missed
FROM ar.v_open_claims;
