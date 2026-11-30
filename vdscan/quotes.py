"""Quote-request agent: rules first, Claude for the rest, staff approve every quote.

1. Rules price a request that comes in through the customer portal with catalog SKUs, the
   way the ERP's price matrix does today. Nothing else is handled by rules.
2. Claude prices everything else, mostly emailed requests: it reads the request, picks the
   catalog item for each line (from a SKU, a description, or the customer's own part
   number), applies the pricing policy and stock, and says when a person must look at it.
3. Guardrails recompute every line from the price list, contract prices and stock. A quote
   priced above the list, discounted past what policy allows without approval, below the
   floor without an approval flag, or with the wrong stock status is blocked and goes to
   staff. The reviewer is left to check that the right items were picked.
4. Staff approve or fix every quote before it is sent (pilot autonomy level a). Each
   customer part number they map goes into the cross-reference table the agent sees the
   next week.

All customers, requests, prices and part numbers are invented and seeded.
"""

from __future__ import annotations

import json
import random
import re
from dataclasses import dataclass, field
from typing import Any

from . import llm
from .synth import NAMES
from .workflows import CATALOG, SKU

TOL = 0.011
FLOOR = 0.70
MAX_EXTRA_WITHOUT_APPROVAL = 0.10
BREAKS = ((100, 0.10), (50, 0.05))
TIERS = {"A": 0.08, "B": 0.04, "C": 0.0}

STOCK = {
    "BV-050-BR": 180,
    "BV-075-BR": 140,
    "GL-NIT-L": 320,
    "GL-NIT-M": 260,
    "BR-6205-2RS": 90,
    "BR-6206-2RS": 70,
    "VB-A48": 45,
    "VB-B52": 40,
    "FT-2020-M8": 400,
    "FT-2025-M13": 120,
    "TP-PTFE-12": 600,
    "HC-SS-04": 900,
    "CB-ZIP-11": 300,
    "SF-GLS-CLR": 240,
    "LB-EP2-14": 150,
    "WD-E7018-18": 30,
}

CUSTOMER_TIER = {
    "C001": "A",
    "C003": "C",
    "C004": "B",
    "C005": "B",
    "C007": "A",
    "C008": "A",
    "C010": "C",
    "C011": "B",
    "C012": "B",
    "C014": "C",
    "C016": "A",
    "C017": "C",
    "C018": "B",
    "C022": "B",
    "C023": "B",
}
# Net contract prices. A contract price replaces list, quantity breaks and tier discount.
CONTRACTS = {
    ("C008", "GL-NIT-L"): 9.10,
    ("C008", "GL-NIT-M"): 9.10,
    ("C007", "FT-2020-M8"): 5.95,
    ("C016", "FT-2025-M13"): 10.80,
    ("C016", "FT-2020-M8"): 5.80,
}
CONTRACT_CUSTOMERS = sorted({c for c, _ in CONTRACTS})
PLAIN_CUSTOMERS = [c for c in CUSTOMER_TIER if c not in CONTRACT_CUSTOMERS]

# Customer part numbers. Two are mapped before the pilot; the rest show up during it, and a
# person maps each one the first time it appears.
SEED_XREF = {("C001", "RM-7731"): "BV-075-BR", ("C012", "APM-BRG-62"): "BR-6206-2RS"}
NEW_XREF = {
    ("C022", "WPV-0412"): ("BV-050-BR", 1),
    ("C023", "JH-F2025"): ("FT-2025-M13", 1),
    ("C017", "HSS-ROD-18"): ("WD-E7018-18", 1),
    ("C014", "GSB-BELT-52"): ("VB-B52", 2),
    ("C005", "OP-6205"): ("BR-6205-2RS", 2),
    ("C011", "SCS-GRS-14"): ("LB-EP2-14", 3),
    ("C004", "NG-GLV-L"): ("GL-NIT-L", 4),
}
# Part-number requests each week: (customer, part number). New ones that week plus ones
# already mapped.
CPN_SCHEDULE = {
    1: [("C022", "WPV-0412"), ("C023", "JH-F2025"), ("C017", "HSS-ROD-18"), ("C001", "RM-7731"), ("C012", "APM-BRG-62")],
    2: [("C014", "GSB-BELT-52"), ("C005", "OP-6205"), ("C022", "WPV-0412"), ("C023", "JH-F2025"), ("C017", "HSS-ROD-18")],
    3: [("C011", "SCS-GRS-14"), ("C014", "GSB-BELT-52"), ("C005", "OP-6205"), ("C022", "WPV-0412"), ("C001", "RM-7731")],
    4: [("C004", "NG-GLV-L"), ("C011", "SCS-GRS-14"), ("C023", "JH-F2025"), ("C012", "APM-BRG-62"), ("C005", "OP-6205")],
}

WEEK_MIX = [
    ("portal", 9),
    ("email_sku", 3),
    ("description", 3),
    ("part_number", 5),
    ("contract", 3),
    ("extra_ok", 1),
    ("extra_floor", 1),
    ("backorder", 2),
    ("ambiguous", 2),
    ("not_stocked", 1),
]

DESCRIBE = {
    "BV-050-BR": "half-inch threaded brass ball valves",
    "BV-075-BR": "3/4 inch brass ball valves, threaded",
    "BR-6205-2RS": "6205 sealed bearings (2RS)",
    "BR-6206-2RS": "6206-2RS bearings",
    "FT-2020-M8": "20x20x2 MERV 8 pleated filters",
    "FT-2025-M13": "20 x 25 x 2 MERV 13 filters",
    "TP-PTFE-12": "rolls of 1/2 inch teflon tape",
    "HC-SS-04": "#4 stainless hose clamps",
    "CB-ZIP-11": "bags of 11 inch black UV zip ties",
    "SF-GLS-CLR": "clear anti-fog safety glasses",
    "LB-EP2-14": "14 oz tubes of EP2 grease",
    "WD-E7018-18": "boxes of 1/8 inch 7018 welding rod (10 lb)",
}
AMBIGUOUS = [
    "Need 6 boxes of nitrile gloves for the packing line, same as usual please.",
    "Can you price a few V-belts for the rooftop air handler? Probably 4.",
    "Quote 40 ball valves in brass please, threaded.",
    "Looking for a price on 20 sealed bearings for the conveyor rollers.",
]
NOT_STOCKED = [
    "Please quote 6 x 2 inch stainless steel gate valves, 150 lb flanged.",
    "Need a price on 3 replacement motors, 5 HP 1800 RPM TEFC.",
    "Can you quote 12 x 3/8 in hydraulic hose assemblies, 48 in long?",
    "Please price 2 rolls of 36 in anti-slip floor tape, yellow.",
]


def learned_xref(week: int) -> dict[tuple[str, str], str]:
    """Part numbers mapped before this week starts."""
    out = dict(SEED_XREF)
    out.update({k: sku for k, (sku, first) in NEW_XREF.items() if first < week})
    return out


def all_xref() -> dict[tuple[str, str], str]:
    return {**SEED_XREF, **{k: sku for k, (sku, _) in NEW_XREF.items()}}


def list_price(sku: str) -> float:
    return SKU[sku][2]


def standard_price(customer: str, sku: str, qty: int, extra: float = 0.0) -> float:
    """Contract price if there is one; else list less quantity break, tier, and any extra discount."""
    if (customer, sku) in CONTRACTS:
        return CONTRACTS[(customer, sku)]
    brk = next((d for q, d in BREAKS if qty >= q), 0.0)
    return round(list_price(sku) * (1 - brk) * (1 - TIERS[CUSTOMER_TIER[customer]]) * (1 - extra), 2)


def below_floor(sku: str, price: float) -> bool:
    return price < round(FLOOR * list_price(sku), 2) - 1e-9


def _line(customer: str, sku: str, qty: int, extra: float = 0.0) -> dict[str, Any]:
    return {"sku": sku, "qty": qty, "unit_price": standard_price(customer, sku, qty, extra), "backorder": qty > STOCK[sku]}


def _label(kind: str, customer: str, lines: list[dict[str, Any]], extra: float = 0.0, review: bool = False) -> dict[str, Any]:
    approval = extra > MAX_EXTRA_WITHOUT_APPROVAL or any(below_floor(ln["sku"], ln["unit_price"]) for ln in lines)
    return {"kind": kind, "customer": customer, "lines": lines, "needs_approval": approval, "needs_review": review}


@dataclass
class QuoteWeek:
    week: int
    requests: list[dict[str, Any]] = field(default_factory=list)


def build_week(week: int) -> QuoteWeek:
    rng = random.Random(f"vdscan-quotes-week-{week}")
    kinds = [k for k, n in WEEK_MIX for _ in range(n)]
    rng.shuffle(kinds)
    cpns = list(CPN_SCHEDULE[week])
    xref = all_xref()
    in_stock_qty = [10, 12, 24, 36, 50, 60, 100, 120]
    describable = sorted(DESCRIBE)
    skus = [s for s, *_ in CATALOG]
    amb = rng.sample(AMBIGUOUS, 2)
    stocked = rng.choice(NOT_STOCKED)
    w = QuoteWeek(week)

    def in_stock_lines(customer: str, pool: list[str], k: int) -> list[tuple[str, int]]:
        out = []
        for sku in rng.sample(pool, k):
            qty = rng.choice([q for q in in_stock_qty if q <= STOCK[sku]])
            out.append((sku, qty))
        return out

    for idx, kind in enumerate(kinds, 1):
        rid = f"W{week}-Q{idx:02d}"
        channel = "email"
        extra = 0.0
        review = False
        if kind == "portal":
            cust = rng.choice(list(CUSTOMER_TIER))
            pairs = in_stock_lines(cust, [s for s in skus if (cust, s) not in CONTRACTS], rng.randint(1, 3))
            channel = "portal"
            text = "\n".join(f"{s} x {q}" for s, q in pairs)
            lines = [_line(cust, s, q) for s, q in pairs]
        elif kind == "email_sku":
            cust = rng.choice(PLAIN_CUSTOMERS)
            pairs = in_stock_lines(cust, skus, rng.randint(1, 3))
            text = "Hi, could you send a quote for " + ", ".join(f"{q} x {s}" for s, q in pairs) + "? Thanks."
            lines = [_line(cust, s, q) for s, q in pairs]
        elif kind == "description":
            cust = rng.choice(PLAIN_CUSTOMERS)
            pairs = in_stock_lines(cust, describable, rng.randint(1, 2))
            text = "Hello, please quote " + " and ".join(f"{q} {DESCRIBE[s]}" for s, q in pairs) + "."
            lines = [_line(cust, s, q) for s, q in pairs]
        elif kind == "part_number":
            cust, cpn = cpns.pop(0)
            sku = xref[(cust, cpn)]
            qty = rng.choice([q for q in (10, 12, 20, 24) if q <= STOCK[sku]])
            text = f"Please quote {qty} of our part {cpn}. Need them next week."
            if (cust, cpn) in learned_xref(week):
                lines = [_line(cust, sku, qty)]
            else:
                lines, review = [], True
        elif kind == "contract":
            cust = rng.choice(CONTRACT_CUSTOMERS)
            con = [s for (c, s) in CONTRACTS if c == cust]
            pairs = [(rng.choice(con), rng.choice([24, 60, 120]))]
            other = [s for s in skus if (cust, s) not in CONTRACTS]
            if rng.random() < 0.5:
                pairs += in_stock_lines(cust, other, 1)
            text = "Quote request: " + "; ".join(f"{q} x {s}" for s, q in pairs) + ". Contract pricing please."
            lines = [_line(cust, s, q) for s, q in pairs]
        elif kind in ("extra_ok", "extra_floor"):
            cust = rng.choice([c for c in PLAIN_CUSTOMERS if CUSTOMER_TIER[c] == "B"])
            extra = 0.10 if kind == "extra_ok" else 0.25
            pairs = in_stock_lines(cust, skus, rng.randint(1, 2))
            if kind == "extra_floor":
                pairs = [(s, 100) for s, _ in pairs if STOCK[s] >= 100] or [("HC-SS-04", 100)]
            text = (
                "Can you quote "
                + ", ".join(f"{q} x {s}" for s, q in pairs)
                + f"? We have a competing bid, so we are asking for an extra {round(extra * 100)}% off every line."
            )
            lines = [_line(cust, s, q, extra) for s, q in pairs]
        elif kind == "backorder":
            cust = rng.choice(PLAIN_CUSTOMERS)
            sku = rng.choice([s for s in skus if STOCK[s] < 100])
            qty = rng.choice([q for q in (60, 100, 150, 200) if q > STOCK[sku]])
            pairs = [(sku, qty)] + in_stock_lines(cust, [s for s in skus if s != sku], 1)
            text = "Please quote " + " and ".join(f"{q} x {s}" for s, q in pairs) + " for a shutdown next month."
            lines = [_line(cust, s, q) for s, q in pairs]
        elif kind == "ambiguous":
            cust = rng.choice(PLAIN_CUSTOMERS)
            text = amb.pop()
            lines, review = [], True
        else:  # not_stocked
            cust = rng.choice(PLAIN_CUSTOMERS)
            text = stocked
            lines, review = [], True
        w.requests.append(
            {
                "id": rid,
                "date": f"2026-12-{1 + 7 * (week - 1):02d}",
                "channel": channel,
                "customer": cust,
                "customer_name": NAMES[cust],
                "text": text,
                "label": _label(kind, cust, lines, extra, review),
            }
        )
    return w


PORTAL_LINE = re.compile(r"^([A-Z0-9-]+) x (\d+)$")


def rules_quote(req: dict[str, Any]) -> dict[str, Any] | None:
    """The ERP price matrix: portal requests whose every line is a catalog SKU and a quantity."""
    if req["channel"] != "portal":
        return None
    lines = []
    for raw in req["text"].splitlines():
        m = PORTAL_LINE.match(raw.strip())
        if not m or m.group(1) not in SKU:
            return None
        lines.append(_line(req["customer"], m.group(1), int(m.group(2))))
    label = _label("rules", req["customer"], lines)
    keep = ("customer", "lines", "needs_approval", "needs_review")
    return {**{k: label[k] for k in keep}, "reason": "portal request priced by the price matrix"}


PROMPT = """You price quote requests for an industrial distributor's inside-sales team. A person
reviews every quote before it goes to the customer, so when you are not sure, say so
instead of guessing.

Request:
{request}

Customer: {customer} ({name}), pricing tier {tier}

Pricing policy:
- List price is the catalog price.
- Quantity breaks: 50 to 99 units 5% off list, 100 or more 10% off list.
- Tier discount applies after the quantity break: tier A 8%, tier B 4%, tier C 0%.
- A contract price for this customer and item replaces list price, quantity breaks, and tier
  discount.
- If the customer asks for an extra discount, apply it after everything above. Up to 10%
  extra may be given without approval; more than 10% needs approval.
- The floor is 70% of list price. Any line below the floor needs approval.
- Round each final unit price to the cent.
- If the quantity is more than the stock on hand, quote the line and mark it backorder.

Catalog (sku | description | unit | list price | on hand):
{catalog}

Contract prices for this customer (sku -> net unit price):
{contracts}

This customer's part numbers that staff have already mapped (customer part -> sku):
{xref}

Rules:
- Pick the catalog item for each line from a SKU, a clear description, or a mapped customer
  part number.
- If an item is not in the catalog, a customer part number is not mapped, or a description
  could match more than one catalog item, do not guess: set needs_review to true and leave
  lines empty.

Reply with one JSON object and nothing else:
{{"customer": "C0xx", "lines": [{{"sku": "...", "qty": 0, "unit_price": 0.00, "backorder": false}}],
 "needs_approval": true/false, "needs_review": true/false, "reason": "one short sentence"}}
"""


def prompt_for(req: dict[str, Any], week: QuoteWeek) -> str:
    cust = req["customer"]
    request = {k: req[k] for k in ("id", "date", "channel", "text")}
    catalog = "\n".join(f"{s} | {d} | {u} | {p:.2f} | {STOCK[s]}" for s, d, u, p in CATALOG)
    contracts = "\n".join(f"{s} -> {p:.2f}" for (c, s), p in sorted(CONTRACTS.items()) if c == cust) or "(none)"
    xref = "\n".join(f"{cpn} -> {sku}" for (c, cpn), sku in sorted(learned_xref(week.week).items()) if c == cust) or "(none yet)"
    return PROMPT.format(
        request=json.dumps(request),
        customer=cust,
        name=NAMES[cust],
        tier=CUSTOMER_TIER[cust],
        catalog=catalog,
        contracts=contracts,
        xref=xref,
    )


def guardrails(p: dict[str, Any], req: dict[str, Any]) -> list[str]:
    """Deterministic checks on a quote. Any failure blocks it and sends it to staff."""
    if p.get("needs_review"):
        return []
    problems = []
    cust = req["customer"]
    if p.get("customer") != cust:
        problems.append(f"quote is for {p.get('customer')}, the request came from {cust}")
    lines = p.get("lines") or []
    if not lines:
        problems.append("quote has no lines and is not sent to review")
    for ln in lines:
        try:
            sku, qty, price = ln["sku"], int(ln["qty"]), float(ln["unit_price"])
        except (KeyError, TypeError, ValueError):
            return ["quote is not in the expected shape"]
        if sku not in SKU:
            problems.append(f"{sku} is not a catalog item")
            continue
        if qty <= 0:
            problems.append(f"{sku} has quantity {qty}")
            continue
        std = standard_price(cust, sku, qty)
        if price > std + TOL:
            problems.append(f"{sku} quoted at {price:.2f}, above the policy price {std:.2f}")
        if price < std - TOL and not p.get("needs_approval"):
            contract = (cust, sku) in CONTRACTS
            if contract or price < round(std * (1 - MAX_EXTRA_WITHOUT_APPROVAL), 2) - TOL:
                problems.append(f"{sku} discounted to {price:.2f} from {std:.2f} without approval")
        if below_floor(sku, price) and not p.get("needs_approval"):
            problems.append(f"{sku} at {price:.2f} is below the floor without approval")
        if bool(ln.get("backorder")) != (qty > STOCK[sku]):
            problems.append(f"{sku} backorder flag does not match {STOCK[sku]} on hand")
    return problems


def _norm(p: dict[str, Any]) -> tuple:
    lines = p.get("lines") or []
    return tuple(sorted((ln["sku"], int(ln["qty"]), round(float(ln["unit_price"]), 2), bool(ln.get("backorder"))) for ln in lines))


def grade(p: dict[str, Any] | None, label: dict[str, Any]) -> str:
    """correct: right quote, or rightly sent to review. over_escalated: safe but sent to staff
    when it did not need to be. wrong: a quote that differs from the right one."""
    if p is None:
        return "wrong"
    if label["needs_review"]:
        return "correct" if p.get("needs_review") else "wrong"
    if p.get("needs_review"):
        return "over_escalated"
    try:
        got, want = _norm(p), _norm(label)
    except (KeyError, TypeError, ValueError):
        return "wrong"
    same = len(got) == len(want) and all(
        g[0] == w[0] and g[1] == w[1] and abs(g[2] - w[2]) <= TOL and g[3] == w[3] for g, w in zip(got, want, strict=True)
    )
    return "correct" if same and bool(p.get("needs_approval")) == label["needs_approval"] else "wrong"


def run_request(req: dict[str, Any], week: QuoteWeek, mode: str = "replay", client: Any = None, rules_only: bool = False) -> dict[str, Any]:
    label = req["label"]
    out: dict[str, Any] = {"id": req["id"], "kind": label["kind"], "cost_usd": 0.0, "latency_s": 0.0}
    proposal = rules_quote(req)
    if proposal is not None:
        out.update(source="rules", proposal=proposal, blocked=[], outcome=grade(proposal, label))
        return out
    if rules_only:
        out.update(source="staff", proposal=None, blocked=[], outcome="to_staff")
        return out
    rec = llm.call(prompt_for(req, week), mode=mode, client=client)
    proposal = llm.parse_json(rec["text"])
    blocked = ["reply had no readable JSON"] if proposal is None else guardrails(proposal, req)
    raw = grade(proposal, label)
    outcome = ("blocked_wrong" if raw == "wrong" else "blocked") if blocked else raw
    out.update(source="claude", proposal=proposal, blocked=blocked, outcome=outcome, cost_usd=rec["cost_usd"], latency_s=rec["latency_s"])
    out["reason"] = (proposal or {}).get("reason", "")
    return out


def run_week(week: QuoteWeek, mode: str = "replay", client: Any = None, rules_only: bool = False) -> list[dict[str, Any]]:
    return [run_request(r, week, mode, client, rules_only) for r in week.requests]
