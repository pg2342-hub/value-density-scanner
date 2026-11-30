"""Synthetic accounts-receivable data for a made-up industrial distributor.

Customers, invoices, payments and remittance text are invented and seeded, so every run
produces the same data. The shapes follow how B2B payments arrive at a distributor: some
quote invoice numbers cleanly, others quote a PO, mistype a number, take a deduction under
the customer's own code, or pay from a parent company's account.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

STANDARD_CODES = {
    "FREIGHT": "freight charge disputed or deducted per agreement",
    "PRICING": "price difference against the customer's contract price",
    "DAMAGED": "goods damaged or returned to vendor",
    "SHORT_SHIP": "fewer units received than invoiced",
    "DISCOUNT": "early-payment discount under 2/10 net 30 terms",
}

CUSTOMERS = [
    ("C001", "Ridgeline Mechanical", None),
    ("C002", "Brightwater Foods Plant 2", "Brightwater Foods Inc"),
    ("C003", "Kessler Fabrication", None),
    ("C004", "Northgate Facilities Services", None),
    ("C005", "Ostrander Packaging", None),
    ("C006", "Halvorsen Mechanical Plant 3", "Halvorsen Group LLC"),
    ("C007", "Delmar Water Authority", None),
    ("C008", "Pinecrest Hospital Engineering", "Pinecrest Health System"),
    ("C009", "Tri-County Electric Coop", None),
    ("C010", "Varga Tool and Die", None),
    ("C011", "Summit Cold Storage", None),
    ("C012", "Arbor Paper Mill", "Arbor Industries Holdings"),
    ("C013", "Coastline Marine Repair", None),
    ("C014", "Granite State Bottling", None),
    ("C015", "Lowell Plastics", None),
    ("C016", "Meridian Building Maintenance", None),
    ("C017", "Hartwell Steel Service", None),
    ("C018", "Fairview School District", None),
    ("C019", "Quarry Road Aggregates", None),
    ("C020", "Ironbridge Railcar", "Ironbridge Transport Co"),
    ("C021", "Clearfield Dairy", None),
    ("C022", "Westbrook Pump and Valve", None),
    ("C023", "Juniper HVAC Contractors", None),
    ("C024", "Redstone Brewing", None),
]
NAMES = {c: n for c, n, _ in CUSTOMERS}
PAYERS = {p: c for c, _, p in CUSTOMERS if p}

# Customer-specific deduction codes and what they mean. Staff teach the agent a code the
# first time they correct one; from the next week it is in the agent's code table.
CUSTOMER_CODES = {
    ("C003", "DC-17"): "PRICING",
    ("C012", "ALW4"): "FREIGHT",
    ("C019", "RTV"): "DAMAGED",
    ("C024", "SS1"): "SHORT_SHIP",
    ("C015", "PRC-ADJ"): "PRICING",
}
# Week in which each code first appears.
CODE_FIRST_WEEK = {"DC-17": 1, "ALW4": 1, "RTV": 2, "SS1": 3, "PRC-ADJ": 4}
# (week, customer, code) for the custom-code deductions that week.
CODE_SCHEDULE = {
    0: [("C003", "DC-17"), ("C012", "ALW4")],
    1: [("C003", "DC-17"), ("C012", "ALW4"), ("C003", "DC-17")],
    2: [("C019", "RTV"), ("C003", "DC-17"), ("C012", "ALW4")],
    3: [("C024", "SS1"), ("C019", "RTV"), ("C003", "DC-17")],
    4: [("C015", "PRC-ADJ"), ("C024", "SS1"), ("C012", "ALW4")],
}

WEEK_MIX = [
    ("clean_single", 8),
    ("clean_multi", 4),
    ("typo_ref", 3),
    ("po_only", 3),
    ("short_std", 2),
    ("discount", 2),
    ("custom_code", 3),
    ("alias_statement", 2),
    ("partial", 1),
    ("duplicate", 1),
    ("unidentified", 1),
]
SAMPLE_MIX = [  # week 0, the 8-item sample the scanner uses
    ("clean_single", 2),
    ("clean_multi", 1),
    ("typo_ref", 1),
    ("po_only", 1),
    ("short_std", 1),
    ("custom_code", 1),
    ("alias_statement", 1),
]


def learned_codes(week: int) -> dict[str, str]:
    """Codes staff have taught the agent before this week starts (week 1 starts empty)."""
    return {f"{c}:{code}": CUSTOMER_CODES[(c, code)] for (c, code) in CUSTOMER_CODES if CODE_FIRST_WEEK[code] < week}


@dataclass
class Week:
    week: int
    open_invoices: list[dict[str, Any]]
    paid_invoices: list[dict[str, Any]]
    payments: list[dict[str, Any]] = field(default_factory=list)


def _money(rng: random.Random, lo: float, hi: float) -> float:
    return round(rng.uniform(lo, hi), 2)


def _invoices(rng: random.Random, week: int) -> tuple[list[dict], list[dict]]:
    open_, paid = [], []
    n = 100000 + week * 7919
    for cust, _, _ in CUSTOMERS:
        for status, count in (("open", rng.randint(4, 7)), ("paid", 2)):
            for _ in range(count):
                n += rng.randint(3, 40)
                inv = {
                    "invoice": f"INV-{n}",
                    "customer": cust,
                    "po": f"{rng.choice(['PO', 'P', ''])}{rng.randint(10000, 99999)}",
                    "date": f"2026-{rng.choice(['09', '10', '10', '11'])}-{rng.randint(1, 28):02d}",
                    "amount": _money(rng, 180, 18500),
                }
                (open_ if status == "open" else paid).append(inv)
    return open_, paid


def _typo(inv: str, rng: random.Random) -> str:
    digits = inv.split("-")[1]
    i = rng.randrange(len(digits) - 1)
    while digits[i] == digits[i + 1]:
        i = (i + 1) % (len(digits) - 1)
    swapped = digits[:i] + digits[i + 1] + digits[i] + digits[i + 2 :]
    return f"INV-{swapped}"


def build_week(week: int, mix: list[tuple[str, int]] | None = None) -> Week:
    rng = random.Random(f"vdscan-week-{week}")
    open_, paid = _invoices(rng, week)
    w = Week(week, open_, paid)
    used: set[str] = set()
    by_cust: dict[str, list[dict]] = {}
    for inv in open_:
        by_cust.setdefault(inv["customer"], []).append(inv)
    codes = list(CODE_SCHEDULE[week])
    pay_date = date(2026, 11, 30) + timedelta(days=7 * max(0, week - 1) + 1)
    kinds = [k for k, n in (mix or WEEK_MIX) for _ in range(n)]
    rng.shuffle(kinds)

    def pick(cust: str | None = None, k: int = 1) -> list[dict]:
        pool = [i for i in (by_cust[cust] if cust else open_) if i["invoice"] not in used]
        chosen = rng.sample(pool, k)
        used.update(i["invoice"] for i in chosen)
        return chosen

    for idx, kind in enumerate(kinds):
        pid = f"W{week}-{idx + 1:02d}"
        channel = rng.choice(["ACH", "ACH", "ACH", "check", "wire"])
        label: dict[str, Any] = {"kind": kind, "deductions": [], "on_account": 0.0, "needs_review": False}
        if kind == "custom_code":
            cust, code = codes.pop(0)
        elif kind == "alias_statement":
            cust = rng.choice([c for c, _, p in CUSTOMERS if p and all(i["invoice"] not in used for i in by_cust[c])])
        else:
            # discounts re-date their invoice, so keep them off customers whose parent pays by statement month
            pool = [c for c, _, p in CUSTOMERS if not (kind == "discount" and p)]
            cust = rng.choice([c for c in pool if sum(i["invoice"] not in used for i in by_cust[c]) >= 3])
        payer = NAMES[cust]

        if kind in ("clean_single", "clean_multi"):
            invs = pick(cust, 1 if kind == "clean_single" else rng.randint(2, 3))
            amt = round(sum(i["amount"] for i in invs), 2)
            refs = ", ".join(f"{i['invoice']} ${i['amount']:,.2f}" for i in invs)
            text = f"Remittance advice from {payer}. Paid: {refs}. Total ${amt:,.2f}."
            label["applications"] = [{"invoice": i["invoice"], "amount": i["amount"]} for i in invs]
        elif kind == "typo_ref":
            (inv,) = pick(cust)
            amt = inv["amount"]
            text = f"{payer} payment ref {_typo(inv['invoice'], rng)} amount {amt:,.2f}"
            label["applications"] = [{"invoice": inv["invoice"], "amount": amt}]
        elif kind == "po_only":
            invs = pick(cust, rng.randint(1, 2))
            amt = round(sum(i["amount"] for i in invs), 2)
            text = f"{payer} - payment for our PO {' and '.join(i['po'] or 'n/a' for i in invs)}, total {amt:,.2f}"
            label["applications"] = [{"invoice": i["invoice"], "amount": i["amount"]} for i in invs]
        elif kind in ("short_std", "discount", "custom_code"):
            (inv,) = pick(cust)
            if kind == "discount":
                # an earned discount: the invoice is inside the 10-day window
                inv["date"] = (pay_date - timedelta(days=rng.randint(3, 9))).isoformat()
                ded = round(inv["amount"] * 0.02, 2)
                note = f"2% discount taken per terms ({ded:,.2f})"
                code = "DISCOUNT"
            elif kind == "short_std":
                code = rng.choice(["FREIGHT", "DAMAGED", "SHORT_SHIP"])
                ded = _money(rng, 40, min(900, inv["amount"] * 0.3))
                note = {
                    "FREIGHT": f"less freight {ded:,.2f} - prepaid and add not agreed",
                    "DAMAGED": f"deducted {ded:,.2f} for 2 cartons received damaged",
                    "SHORT_SHIP": f"short shipped, deducted {ded:,.2f}",
                }[code]
            else:
                ded = _money(rng, 60, min(1200, inv["amount"] * 0.3))
                note = f"Ded code {code} {ded:,.2f}"
            paid_amt = round(inv["amount"] - ded, 2)
            text = f"{payer} paid {inv['invoice']} {paid_amt:,.2f}. {note}"
            amt = paid_amt
            label["applications"] = [{"invoice": inv["invoice"], "amount": paid_amt}]
            if kind == "custom_code":
                mapped = learned_codes(week).get(f"{cust}:{code}")
                label["deductions"] = [{"invoice": inv["invoice"], "amount": ded, "code": mapped or "UNMAPPED"}]
                label["needs_review"] = mapped is None
                label["customer_code"] = code
            else:
                label["deductions"] = [{"invoice": inv["invoice"], "amount": ded, "code": code}]
        elif kind == "alias_statement":
            pool = [i for i in by_cust[cust] if i["invoice"] not in used]
            month = rng.choice(sorted({i["date"][:7] for i in pool}))
            invs = [i for i in pool if i["date"].startswith(month)]
            used.update(i["invoice"] for i in invs)
            amt = round(sum(i["amount"] for i in invs), 2)
            payer = next(p for c, _, p in CUSTOMERS if c == cust)
            month_name = {"2026-09": "September", "2026-10": "October", "2026-11": "November"}[month]
            text = f"{payer} AP: payment of {month_name} invoices, {amt:,.2f}"
            label["applications"] = [{"invoice": i["invoice"], "amount": i["amount"]} for i in invs]
        elif kind == "partial":
            (inv,) = pick(cust)
            amt = round(inv["amount"] / 2, 2)
            text = f"{payer}: partial payment on {inv['invoice']}, {amt:,.2f}. Balance to follow next week."
            label["applications"] = [{"invoice": inv["invoice"], "amount": amt}]
        elif kind == "duplicate":
            inv = rng.choice([i for i in paid if i["customer"] == cust])
            amt = inv["amount"]
            text = f"Remittance {payer}: {inv['invoice']} ${amt:,.2f}"
            label["applications"] = []
            label["on_account"] = amt
            label["needs_review"] = True
        elif kind == "unidentified":
            payer = rng.choice(["J&R Holdings", "MRC Services LLC", "A. Patel"])
            cust = None
            amt = _money(rng, 300, 4000)
            text = f"{payer} {channel} credit {amt:,.2f} ref INV {rng.randint(1000, 9999)}"
            label["applications"] = []
            label["on_account"] = amt
            label["needs_review"] = True
        else:
            raise ValueError(kind)
        label["customer"] = cust
        w.payments.append(
            {"id": pid, "date": pay_date.isoformat(), "channel": channel, "payer": payer, "amount": amt, "remittance": text, "label": label}
        )
    return w


def sample_week() -> Week:
    return build_week(0, SAMPLE_MIX)
