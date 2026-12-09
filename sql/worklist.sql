-- Prioritized follow-up worklist: open claims joined to their stored score.
-- Scores are written by the Python scorer (src/ar_demo/scoring.py).
SELECT
    s.score,
    v.claim_id, v.claim_number, v.payer_id, v.payer_name, v.status,
    v.denial_code, v.denial_category, v.cpt_code, v.date_of_service,
    v.age_days, v.aging_bucket, v.balance, v.billed_amount, v.expected_amount,
    v.paid_amount, v.deadline_type, v.deadline_date, v.days_to_deadline,
    v.last_followup_date, v.followup_count,
    s.breakdown
FROM ar.v_open_claims v
LEFT JOIN ar.claim_scores s USING (claim_id)
ORDER BY s.score DESC NULLS LAST, v.age_days DESC, v.claim_id;
