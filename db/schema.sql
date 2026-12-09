-- =====================================================================
-- AR Follow-up Demo — PostgreSQL schema
-- PERSONAL DEMO PROJECT. SYNTHETIC DATA ONLY. NO REAL PATIENT DATA (PHI).
-- =====================================================================
-- Re-runnable: drops and recreates everything in schema "ar".

DROP SCHEMA IF EXISTS ar CASCADE;
CREATE SCHEMA ar;
SET search_path TO ar, public;

-- One row: the "as of" date every age/deadline calculation uses.
-- A production system would use current_date; a fixed snapshot date keeps
-- the demo reproducible and the tests deterministic.
CREATE TABLE ar_snapshot (
    id          smallint PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    as_of_date  date        NOT NULL,
    seed        integer     NOT NULL,
    generated_at timestamptz NOT NULL DEFAULT now(),
    note        text        NOT NULL DEFAULT 'SYNTHETIC DATA - personal demo'
);

CREATE TABLE payers (
    payer_id            text PRIMARY KEY,
    payer_name          text NOT NULL,
    payer_type          text NOT NULL CHECK (payer_type IN
                          ('Commercial','Medicare','Medicaid','Medicare Advantage','Workers Comp')),
    timely_filing_days  integer NOT NULL CHECK (timely_filing_days > 0),
    appeal_window_days  integer NOT NULL CHECK (appeal_window_days > 0),
    avg_days_to_pay     integer NOT NULL,
    phone               text NOT NULL,   -- fictional 555 numbers
    portal_url          text NOT NULL    -- .example domains only
);

CREATE TABLE providers (
    provider_id  text PRIMARY KEY,
    provider_name text NOT NULL,
    specialty    text NOT NULL
);

-- Patients are pseudonymous: no names, no addresses, no real identifiers.
CREATE TABLE patients (
    patient_id  text PRIMARY KEY,           -- e.g. PT-00042
    member_id   text NOT NULL,              -- e.g. SYNM-4F2A91C0
    birth_year  integer NOT NULL CHECK (birth_year BETWEEN 1920 AND 2026)
);

-- CARC-style denial codes with our own short descriptions.
CREATE TABLE denial_reasons (
    denial_code     text PRIMARY KEY,       -- e.g. CO-197
    description     text NOT NULL,
    category        text NOT NULL CHECK (category IN
                      ('eligibility','authorization','coding','documentation',
                       'coordination_of_benefits','duplicate','timely_filing','non_covered')),
    is_correctable  boolean NOT NULL,       -- fixable by corrected claim vs. needs appeal/write-off
    typical_action  text NOT NULL
);

CREATE TABLE claims (
    claim_id            bigint PRIMARY KEY,
    claim_number        text NOT NULL UNIQUE,      -- e.g. SYN-2026-000123
    patient_id          text NOT NULL REFERENCES patients,
    provider_id         text NOT NULL REFERENCES providers,
    payer_id            text NOT NULL REFERENCES payers,
    cpt_code            text NOT NULL,
    date_of_service     date NOT NULL,
    submitted_date      date NOT NULL,
    billed_amount       numeric(12,2) NOT NULL CHECK (billed_amount > 0),
    expected_amount     numeric(12,2) NOT NULL CHECK (expected_amount >= 0),  -- contracted/allowed
    paid_amount         numeric(12,2) NOT NULL DEFAULT 0 CHECK (paid_amount >= 0),
    status              text NOT NULL CHECK (status IN
                          ('no_response','acknowledged','pending','denied',
                           'partially_paid','appealed','paid','closed_denied')),
    denial_code         text REFERENCES denial_reasons,
    adjudicated_date    date,                      -- first payer decision (paid/denied)
    last_followup_date  date,
    followup_count      integer NOT NULL DEFAULT 0,
    is_open             boolean NOT NULL,
    CHECK (submitted_date >= date_of_service),
    -- a denial code is present exactly when the claim is (or was) denied
    CHECK ((status IN ('denied','closed_denied','appealed')) = (denial_code IS NOT NULL)),
    CHECK ((status IN ('no_response','acknowledged','pending')) = (adjudicated_date IS NULL)),
    CHECK (is_open = (status NOT IN ('paid','closed_denied')))
);

CREATE INDEX claims_open_idx  ON claims (is_open) WHERE is_open;
CREATE INDEX claims_payer_idx ON claims (payer_id);
CREATE INDEX claims_dos_idx   ON claims (date_of_service);

CREATE TABLE claim_events (
    event_id    bigserial PRIMARY KEY,
    claim_id    bigint NOT NULL REFERENCES claims ON DELETE CASCADE,
    event_date  date NOT NULL,
    event_type  text NOT NULL CHECK (event_type IN
                  ('submitted','acknowledged','denied','paid','partial_payment',
                   'followup_call','appeal_filed','resubmitted','note')),
    amount      numeric(12,2),
    denial_code text REFERENCES denial_reasons,
    note        text
);
CREATE INDEX claim_events_claim_idx ON claim_events (claim_id, event_date);

-- Priority scores are computed in Python (single source of truth for the
-- formula) and written here so SQL/BI consumers can use them.
CREATE TABLE claim_scores (
    claim_id        bigint PRIMARY KEY REFERENCES claims ON DELETE CASCADE,
    score           numeric(5,1) NOT NULL,
    score_version   text NOT NULL,
    breakdown       jsonb NOT NULL,   -- per-factor points + plain-English reasons
    scored_at       timestamptz NOT NULL DEFAULT now()
);

-- Audit trail + cache for LLM suggestions. Suggestions are drafts for a human;
-- nothing is ever sent to a payer automatically.
CREATE TABLE llm_suggestions (
    suggestion_id   bigserial PRIMARY KEY,
    claim_id        bigint NOT NULL REFERENCES claims ON DELETE CASCADE,
    cache_key       text NOT NULL,
    source          text NOT NULL CHECK (source IN ('llm','rules_fallback')),
    model           text,
    next_action     text NOT NULL,
    payload         jsonb NOT NULL,
    created_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (claim_id, cache_key)
);

-- ---------------------------------------------------------------------
-- Base view: open claims with balance, age and the deadline that matters.
-- ---------------------------------------------------------------------
CREATE VIEW v_open_claims AS
WITH snap AS (SELECT as_of_date FROM ar_snapshot)
SELECT
    c.*,
    p.payer_name,
    p.payer_type,
    p.timely_filing_days,
    p.appeal_window_days,
    p.avg_days_to_pay,
    p.phone        AS payer_phone,
    pt.member_id,
    pt.birth_year,
    d.description  AS denial_description,
    d.category     AS denial_category,
    d.is_correctable,
    (c.expected_amount - c.paid_amount)                       AS balance,
    (snap.as_of_date - c.date_of_service)                     AS age_days,
    (snap.as_of_date - c.submitted_date)                      AS days_since_submit,
    (snap.as_of_date - COALESCE(c.last_followup_date, c.submitted_date)) AS days_since_touch,
    -- Which deadline governs this claim right now:
    --   denied / partially paid -> appeal window from the payer decision
    --   no response from payer  -> timely filing limit from date of service
    --   otherwise (on file, in process) -> none
    CASE
      WHEN c.status IN ('denied','partially_paid') THEN 'appeal'
      WHEN c.status = 'no_response'                THEN 'timely_filing'
      ELSE 'none'
    END AS deadline_type,
    CASE
      WHEN c.status IN ('denied','partially_paid')
           THEN c.adjudicated_date + p.appeal_window_days
      WHEN c.status = 'no_response'
           THEN c.date_of_service + p.timely_filing_days
    END AS deadline_date,
    CASE
      WHEN c.status IN ('denied','partially_paid')
           THEN (c.adjudicated_date + p.appeal_window_days) - snap.as_of_date
      WHEN c.status = 'no_response'
           THEN (c.date_of_service + p.timely_filing_days) - snap.as_of_date
    END AS days_to_deadline,
    CASE
      WHEN snap.as_of_date - c.date_of_service <= 30  THEN '0-30'
      WHEN snap.as_of_date - c.date_of_service <= 60  THEN '31-60'
      WHEN snap.as_of_date - c.date_of_service <= 90  THEN '61-90'
      WHEN snap.as_of_date - c.date_of_service <= 120 THEN '91-120'
      WHEN snap.as_of_date - c.date_of_service <= 180 THEN '121-180'
      ELSE '180+'
    END AS aging_bucket
FROM claims c
CROSS JOIN snap
JOIN payers p USING (payer_id)
JOIN patients pt USING (patient_id)
LEFT JOIN denial_reasons d USING (denial_code)
WHERE c.is_open;

COMMENT ON VIEW v_open_claims IS
  'Open claims with balance, age from date of service, governing deadline and aging bucket. Synthetic data.';
