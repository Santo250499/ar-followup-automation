"""LLM-assisted next action + payer-call script, with guardrails.

How it works
------------
1. ``build_prompt`` packs a *minimum necessary* set of synthetic claim fields
   plus the score breakdown into a prompt. No patient name/DOB/address ever
   exists in this demo; in a real deployment you would need a BAA with the
   model vendor and a de-identification review before sending anything.
2. The model must answer with JSON choosing ``next_action`` from a fixed list
   (``ALLOWED_ACTIONS``). Free-text actions are rejected.
3. ``validate`` checks structure, the action enum, lengths, and a
   hallucination guard: any dollar amount in the output must be one that was
   in the input.
4. If there is no API key, the call fails, or validation fails, we fall back to
   a deterministic rules-based suggestion. The UI shows which source was used.

Suggestions are drafts for a human biller. Nothing is sent to a payer.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Mapping

from .scoring import ScoreResult

PROMPT_VERSION = "p1"
DEFAULT_MODEL = "claude-sonnet-5-5"

ALLOWED_ACTIONS = {
    "check_claim_status": "Call/portal check: confirm the claim is on file and where it is",
    "resubmit_claim": "Payer has no record: resubmit (with proof of timely filing if close)",
    "submit_corrected_claim": "Fix the billing/coding error and send a corrected claim",
    "verify_eligibility_and_rebill": "Re-verify coverage; bill the right payer or the patient",
    "confirm_cob_and_rebill": "Confirm primary/secondary order and bill the primary first",
    "request_retro_authorization": "Ask for retro-authorization; appeal if refused",
    "send_records": "Send the requested medical records / attachment",
    "file_appeal": "File a written appeal with supporting documentation",
    "dispute_underpayment": "Dispute the payment against the contracted rate",
    "check_appeal_status": "Follow up on an appeal already filed",
    "write_off_review": "Route to a supervisor for write-off / adjustment review",
}

# Rules: what a careful biller would do by default.
DENIAL_CODE_ACTION = {
    "CO-16": "submit_corrected_claim", "CO-11": "submit_corrected_claim",
    "CO-4": "submit_corrected_claim", "CO-15": "submit_corrected_claim",
    "CO-27": "verify_eligibility_and_rebill", "CO-31": "verify_eligibility_and_rebill",
    "CO-22": "confirm_cob_and_rebill", "CO-197": "request_retro_authorization",
    "CO-50": "file_appeal", "CO-252": "send_records",
    "CO-18": "check_claim_status", "CO-29": "write_off_review", "CO-96": "write_off_review",
}

SYSTEM_PROMPT = """You are an assistant for a medical billing accounts-receivable team.
This is a demo using SYNTHETIC data only. You draft a recommended next step and a short
phone script for a human biller to review. You never contact anyone yourself.

Rules:
- Choose next_action from this exact list: {actions}
- Use only facts given in the claim data. Do not invent amounts, dates, codes, policy
  numbers or payer rules. If something is unknown, write it as a [placeholder].
- The call script is what the biller says to the payer rep: 5 to 9 short lines.
- Respond with a single JSON object and nothing else, with keys:
  next_action (string), rationale (string, max 2 sentences),
  call_script (array of strings), have_ready (array of strings),
  escalate_if (string)."""


@dataclass
class Suggestion:
    claim_id: int
    source: str                     # "llm" or "rules_fallback"
    model: str | None
    next_action: str
    rationale: str
    call_script: list[str]
    have_ready: list[str]
    escalate_if: str
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


# --------------------------------------------------------------------------
# Prompt
# --------------------------------------------------------------------------
PROMPT_FIELDS = ["claim_number", "payer_name", "payer_type", "status", "denial_code",
                 "denial_description", "denial_category", "cpt_code", "date_of_service",
                 "submitted_date", "adjudicated_date", "age_days", "billed_amount",
                 "expected_amount", "paid_amount", "balance", "deadline_type",
                 "deadline_date", "days_to_deadline", "followup_count", "last_followup_date"]


def _jsonable(v):
    if v is None:
        return None
    if hasattr(v, "isoformat"):
        return v.isoformat()[:10]
    if isinstance(v, float):
        return round(v, 2)
    return v


def claim_facts(row: Mapping[str, Any]) -> dict:
    return {k: _jsonable(row.get(k)) for k in PROMPT_FIELDS}


def build_prompt(row: Mapping[str, Any], score: ScoreResult) -> tuple[str, str]:
    system = SYSTEM_PROMPT.format(actions=", ".join(ALLOWED_ACTIONS))
    user = json.dumps({
        "claim": claim_facts(row),
        "priority_score": score.score,
        "score_reasons": [f.reason for f in score.factors if f.points != 0],
        "action_definitions": ALLOWED_ACTIONS,
    }, indent=2)
    return system, user


def cache_key(system: str, user: str, model: str) -> str:
    h = hashlib.sha256(f"{PROMPT_VERSION}|{model}|{system}|{user}".encode()).hexdigest()
    return h[:24]


# --------------------------------------------------------------------------
# Validation
# --------------------------------------------------------------------------
_MONEY_RE = re.compile(r"\$\s?([\d,]+(?:\.\d{1,2})?)")


def _allowed_amounts(row: Mapping[str, Any]) -> set[float]:
    keys = ("billed_amount", "expected_amount", "paid_amount", "balance")
    return {round(float(row[k]), 2) for k in keys if row.get(k) is not None}


def extract_json(text: str) -> dict:
    """Parse the first JSON object in the text (tolerates ```json fences)."""
    text = text.strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object found")
    return json.loads(text[start:end + 1])


def validate(obj: dict, row: Mapping[str, Any]) -> list[str]:
    """Return a list of problems; empty list means the output is usable."""
    problems = []
    if obj.get("next_action") not in ALLOWED_ACTIONS:
        problems.append(f"next_action {obj.get('next_action')!r} not in allowed list")
    script = obj.get("call_script")
    if not isinstance(script, list) or not (3 <= len(script) <= 12) \
            or not all(isinstance(s, str) and s.strip() for s in script):
        problems.append("call_script must be a list of 3-12 non-empty strings")
    if not isinstance(obj.get("rationale"), str) or not obj["rationale"].strip():
        problems.append("rationale missing")
    if not isinstance(obj.get("have_ready", []), list):
        problems.append("have_ready must be a list")
    # Hallucination guard: every $ amount must come from the input.
    allowed = _allowed_amounts(row)
    blob = json.dumps(obj)
    for m in _MONEY_RE.finditer(blob):
        amt = round(float(m.group(1).replace(",", "")), 2)
        if amt not in allowed:
            problems.append(f"amount ${amt:,.2f} is not in the claim data")
    return problems


# --------------------------------------------------------------------------
# Rules fallback (also the baseline the LLM must beat)
# --------------------------------------------------------------------------
def render_script(lines: list[str], row: Mapping[str, Any]) -> list[str]:
    """Fill identifiers locally, after the model call, so they never go to the LLM."""
    member = row.get("member_id")
    return [ln.replace("[member ID]", member) if member else ln for ln in lines]


def rules_action(row: Mapping[str, Any]) -> str:
    status = row["status"]
    dtd = row.get("days_to_deadline")
    if status == "denied":
        if dtd is not None and dtd < 0:
            return "write_off_review"
        return DENIAL_CODE_ACTION.get(row.get("denial_code"), "file_appeal")
    if status == "partially_paid":
        return "dispute_underpayment"
    if status == "appealed":
        return "check_appeal_status"
    if status == "no_response":
        return "resubmit_claim" if (row.get("days_since_submit") or 0) >= 30 else "check_claim_status"
    return "check_claim_status"


def rules_suggestion(row: Mapping[str, Any], warnings: list[str] | None = None) -> Suggestion:
    action = rules_action(row)
    f = claim_facts(row)
    dos, payer = f["date_of_service"], f["payer_name"]
    script = [
        "Hi, this is [your name] calling from [practice name] about a claim status.",
        "Provider NPI [NPI] and Tax ID [TIN] for verification.",
        f"Claim {f['claim_number']}, member ID [member ID], date of service {dos}, "
        f"billed ${f['billed_amount']:,.2f}.",
    ]
    ask = {
        "check_claim_status": "Can you confirm the claim is on file and its current status?",
        "resubmit_claim": "We have no response on file. Is there any record of this claim? "
                          "If not, how do you want it resubmitted, and will you accept our "
                          "clearinghouse acceptance report as proof of timely filing?",
        "submit_corrected_claim": f"The claim denied {f['denial_code']}. Which field needs "
                                  "correcting, and should the corrected claim use frequency code 7?",
        "verify_eligibility_and_rebill": "Can you confirm the member's coverage dates on the "
                                         "date of service and any other coverage on file?",
        "confirm_cob_and_rebill": "Which payer do you show as primary on the date of service, "
                                  "and do you need the primary's EOB?",
        "request_retro_authorization": "Is retro-authorization possible for this service, and "
                                       "what is the process and fax/portal for the request?",
        "send_records": "What specific records or attachment do you need, and where do I send them?",
        "file_appeal": "What is the appeal address or portal, the deadline, and which documents "
                       "should the appeal include?",
        "dispute_underpayment": f"We received ${f['paid_amount']:,.2f} against an expected "
                                f"${f['expected_amount']:,.2f}. Can you explain how the "
                                "allowed amount was calculated?",
        "check_appeal_status": "We filed an appeal on this claim. Has it been received, and "
                               "when is a decision expected?",
        "write_off_review": "Is there any reconsideration path left for this claim, given "
                            "the deadline has passed?",
    }[action]
    script += [ask,
               "Can I have your name and a call reference number?",
               "Thank you, I'll note that on the account."]
    reason = {
        "denied": f"Denied {f['denial_code']} ({row.get('denial_description') or 'see code'}).",
        "partially_paid": "Paid below the expected (contracted) amount.",
        "appealed": "Appeal already filed; needs status follow-up.",
        "no_response": f"No payer response {row.get('days_since_submit')} days after submission.",
    }.get(row["status"], "Claim in process with the payer.")
    if row.get("days_to_deadline") is not None:
        d = int(row["days_to_deadline"])
        label = row.get("deadline_type", "").replace("_", " ").capitalize()
        reason += (f" {label} deadline passed {-d} days ago." if d < 0
                   else f" {label} deadline in {d} days.")
    escalate = ("Deadline passed or under 14 days and the payer will not commit to a fix: "
                "escalate to the AR supervisor today.")
    return Suggestion(
        claim_id=int(row["claim_id"]), source="rules_fallback", model=None,
        next_action=action, rationale=reason, call_script=script,
        have_ready=["Claim copy (CMS-1500/837)", "EOB/remit if any", "Clearinghouse acceptance report",
                    "Provider NPI and Tax ID", "Member ID card copy"],
        escalate_if=escalate, warnings=warnings or [],
    )


# --------------------------------------------------------------------------
# Model call
# --------------------------------------------------------------------------
CompleteFn = Callable[[str, str], str]   # (system, user) -> raw text


def anthropic_complete_fn(model: str | None = None) -> CompleteFn | None:
    """Return a completion function backed by the Anthropic API, or None if unavailable."""
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return None
    try:
        import anthropic
    except ImportError:
        return None
    client = anthropic.Anthropic()
    model = model or os.environ.get("AR_DEMO_MODEL", DEFAULT_MODEL)

    def complete(system: str, user: str) -> str:
        resp = client.messages.create(
            model=model, max_tokens=1200, system=system,
            messages=[{"role": "user", "content": user}],
        )
        return "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")

    complete.model = model  # type: ignore[attr-defined]
    return complete


def suggest(row: Mapping[str, Any], score: ScoreResult,
            complete: CompleteFn | None = None, model: str | None = None) -> Suggestion:
    """Get an LLM suggestion, falling back to rules on any problem."""
    if complete is None:
        return rules_suggestion(row, ["No LLM configured (set ANTHROPIC_API_KEY); rules used."])
    model = model or getattr(complete, "model", None)
    system, user = build_prompt(row, score)
    try:
        raw = complete(system, user)
        obj = extract_json(raw)
    except Exception as exc:  # network error, bad JSON, etc.
        return rules_suggestion(row, [f"LLM call/parse failed ({type(exc).__name__}); rules used."])
    problems = validate(obj, row)
    if problems:
        return rules_suggestion(row, ["LLM output rejected: " + "; ".join(problems)])
    return Suggestion(
        claim_id=int(row["claim_id"]), source="llm", model=model,
        next_action=obj["next_action"], rationale=obj["rationale"].strip(),
        call_script=[s.strip() for s in obj["call_script"]],
        have_ready=[str(s) for s in obj.get("have_ready", [])],
        escalate_if=str(obj.get("escalate_if", "")),
    )
