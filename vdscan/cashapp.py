"""Cash-application agent: rules first, Claude for the rest, staff approve every posting.

1. Rules match a payment when every invoice number it quotes is open and the amounts add
   up exactly. Nothing else is guessed by rules.
2. Claude proposes an application for everything else: which customer, which invoices, any
   deduction and its reason code, and whether staff must look at it.
3. Guardrails check Claude's proposal (the amounts tie to the payment, invoices are open and
   belong to that customer, codes are known). A proposal that fails is blocked and goes to
   staff as an exception.
4. Staff approve or fix every proposal before it posts (pilot autonomy level a). Each
   correction to a customer's own deduction code goes into the code table the agent sees
   the next week.
"""

from __future__ import annotations

import json
import re
from typing import Any

from . import llm
from .synth import CUSTOMERS, STANDARD_CODES, Week, learned_codes

INV = re.compile(r"INV-\d{6}")
TOL = 0.011

PROMPT = """You apply incoming customer payments to open invoices for an industrial distributor's
accounts-receivable team. A person reviews every proposal before anything posts, so when
you are not sure, say so instead of guessing.

Payment:
{payment}

Customers (id, name, and the parent company that sometimes pays for them):
{customers}

Open invoices (invoice, customer, PO, date, open amount):
{open_invoices}

Invoices already paid in full in the last 60 days:
{paid_invoices}

Standard deduction codes:
{codes}

Customer deduction codes staff have already mapped (customer:code -> standard code):
{learned}

Rules:
- Apply the payment to the invoices it pays. A mistyped invoice number, a PO number or a
  parent company's statement payment can identify invoices when the amounts tie exactly.
- If the customer paid less than an invoice and gives a reason, apply what was paid and
  record the difference as a deduction with a standard code. If the customer uses its own
  code, use the mapping above; if the code is not mapped, use code UNMAPPED and set
  needs_review to true.
- A partial payment with no deduction reason is applied as paid; the rest stays open.
- If you cannot identify the customer or the invoices, or the payment matches an invoice
  that is already paid, put the amount on account and set needs_review to true.
- applications plus on_account must equal the payment amount exactly.

Reply with one JSON object and nothing else:
{{"customer": "C0xx or null", "applications": [{{"invoice": "INV-...", "amount": 0.00}}],
 "deductions": [{{"invoice": "INV-...", "amount": 0.00, "code": "..."}}],
 "on_account": 0.00, "needs_review": true/false, "reason": "one short sentence"}}
"""


def rules_match(payment: dict[str, Any], week: Week) -> dict[str, Any] | None:
    open_by_inv = {i["invoice"]: i for i in week.open_invoices}
    refs = INV.findall(payment["remittance"])
    if not refs or any(r not in open_by_inv for r in refs):
        return None
    invs = [open_by_inv[r] for r in dict.fromkeys(refs)]
    if len({i["customer"] for i in invs}) != 1:
        return None
    if abs(sum(i["amount"] for i in invs) - payment["amount"]) > TOL:
        return None
    return {
        "customer": invs[0]["customer"],
        "applications": [{"invoice": i["invoice"], "amount": i["amount"]} for i in invs],
        "deductions": [],
        "on_account": 0.0,
        "needs_review": False,
        "reason": "invoice numbers quoted and amounts tie",
    }


def prompt_for(payment: dict[str, Any], week: Week) -> str:
    pay = {k: payment[k] for k in ("id", "date", "channel", "payer", "amount", "remittance")}
    customers = "\n".join(f"{c} | {n} | {p or '-'}" for c, n, p in CUSTOMERS)
    open_lines = "\n".join(f"{i['invoice']} | {i['customer']} | {i['po']} | {i['date']} | {i['amount']:.2f}" for i in week.open_invoices)
    paid_lines = "\n".join(f"{i['invoice']} | {i['customer']} | {i['amount']:.2f}" for i in week.paid_invoices)
    codes = "\n".join(f"{k}: {v}" for k, v in STANDARD_CODES.items())
    learned = "\n".join(f"{k} -> {v}" for k, v in sorted(learned_codes(week.week).items())) or "(none yet)"
    return PROMPT.format(
        payment=json.dumps(pay), customers=customers, open_invoices=open_lines, paid_invoices=paid_lines, codes=codes, learned=learned
    )


def guardrails(p: dict[str, Any], payment: dict[str, Any], week: Week) -> list[str]:
    """Deterministic checks on a proposal. Any failure blocks it and sends it to staff."""
    problems = []
    open_by_inv = {i["invoice"]: i for i in week.open_invoices}
    apps = p.get("applications") or []
    deds = p.get("deductions") or []
    try:
        total = sum(float(a["amount"]) for a in apps) + float(p.get("on_account") or 0)
    except (KeyError, TypeError, ValueError):
        return ["proposal is not in the expected shape"]
    if abs(total - payment["amount"]) > TOL:
        problems.append(f"applied {total:.2f} does not equal the payment {payment['amount']:.2f}")
    cust = p.get("customer")
    for a in apps:
        inv = open_by_inv.get(a.get("invoice"))
        if inv is None:
            problems.append(f"{a.get('invoice')} is not an open invoice")
            continue
        if cust and inv["customer"] != cust:
            problems.append(f"{a['invoice']} belongs to {inv['customer']}, not {cust}")
        ded = sum(float(d["amount"]) for d in deds if d.get("invoice") == a["invoice"])
        if float(a["amount"]) + ded > inv["amount"] + TOL:
            problems.append(f"{a['invoice']} applied plus deducted exceeds its open amount")
    for d in deds:
        if d.get("code") not in STANDARD_CODES and d.get("code") != "UNMAPPED":
            problems.append(f"unknown deduction code {d.get('code')}")
        if d.get("invoice") not in {a.get("invoice") for a in apps}:
            problems.append(f"deduction on {d.get('invoice')} has no matching application")
    if any(d.get("code") == "UNMAPPED" for d in deds) and not p.get("needs_review"):
        problems.append("UNMAPPED deduction must go to review")
    return problems


def _norm(p: dict[str, Any]) -> tuple:
    apps = tuple(sorted((a["invoice"], round(float(a["amount"]), 2)) for a in p.get("applications") or []))
    deds = tuple(sorted((d["invoice"], round(float(d["amount"]), 2), d["code"]) for d in p.get("deductions") or []))
    return (p.get("customer"), apps, deds, round(float(p.get("on_account") or 0), 2))


def grade(p: dict[str, Any] | None, label: dict[str, Any]) -> str:
    """correct: right posting, or rightly sent to review. over_escalated: safe but sent to staff
    when it did not need to be. wrong: a posting that differs from the right one."""
    if p is None:
        return "wrong"
    if label["needs_review"]:
        return "correct" if p.get("needs_review") else "wrong"
    if p.get("needs_review"):
        return "over_escalated"
    try:
        return "correct" if _norm(p) == _norm(label) else "wrong"
    except (KeyError, TypeError, ValueError):
        return "wrong"


def run_payment(payment: dict[str, Any], week: Week, mode: str = "replay", client: Any = None, rules_only: bool = False) -> dict[str, Any]:
    label = payment["label"]
    proposal = rules_match(payment, week)
    out: dict[str, Any] = {"id": payment["id"], "kind": label["kind"], "cost_usd": 0.0, "latency_s": 0.0}
    if proposal is not None:
        out.update(source="rules", proposal=proposal, blocked=[], outcome=grade(proposal, label))
        return out
    if rules_only:
        out.update(source="staff", proposal=None, blocked=[], outcome="to_staff")
        return out
    rec = llm.call(prompt_for(payment, week), mode=mode, client=client)
    proposal = llm.parse_json(rec["text"])
    blocked = ["reply had no readable JSON"] if proposal is None else guardrails(proposal, payment, week)
    raw = grade(proposal, label)
    if blocked:
        outcome = "blocked_wrong" if raw == "wrong" else "blocked"
    else:
        outcome = raw
    out.update(source="claude", proposal=proposal, blocked=blocked, outcome=outcome, cost_usd=rec["cost_usd"], latency_s=rec["latency_s"])
    out["reason"] = (proposal or {}).get("reason", "")
    return out


def run_week(week: Week, mode: str = "replay", client: Any = None, rules_only: bool = False) -> list[dict[str, Any]]:
    return [run_payment(p, week, mode, client, rules_only) for p in week.payments]
