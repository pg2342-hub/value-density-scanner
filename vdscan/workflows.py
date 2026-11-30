"""Sample cases for the other back-office workflows the scanner scores.

Each workflow has eight seeded, labeled cases, a prompt, and a grader. Outcomes use the
same three words as cash application: correct (right answer, or rightly sent to a person),
over_escalated (sent to a person when it did not need to be), and wrong.
"""

from __future__ import annotations

import json
import random
from typing import Any

CATALOG = [
    ("BV-050-BR", "1/2 in brass ball valve, threaded", "ea", 14.80),
    ("BV-075-BR", "3/4 in brass ball valve, threaded", "ea", 19.60),
    ("GL-NIT-L", "nitrile gloves, large, box of 100", "box", 11.25),
    ("GL-NIT-M", "nitrile gloves, medium, box of 100", "box", 11.25),
    ("BR-6205-2RS", "6205-2RS sealed deep groove ball bearing", "ea", 6.90),
    ("BR-6206-2RS", "6206-2RS sealed deep groove ball bearing", "ea", 8.40),
    ("VB-A48", "A48 V-belt", "ea", 12.10),
    ("VB-B52", "B52 V-belt", "ea", 15.30),
    ("FT-2020-M8", "20x20x2 MERV 8 pleated air filter", "ea", 7.45),
    ("FT-2025-M13", "20x25x2 MERV 13 pleated air filter", "ea", 13.90),
    ("TP-PTFE-12", "PTFE thread seal tape, 1/2 in x 520 in", "roll", 1.35),
    ("HC-SS-04", "#4 stainless worm-gear hose clamp", "ea", 0.95),
    ("CB-ZIP-11", "11 in UV-black cable ties, bag of 100", "bag", 6.20),
    ("SF-GLS-CLR", "clear safety glasses, anti-fog", "ea", 4.10),
    ("LB-EP2-14", "EP2 multipurpose grease, 14 oz cartridge", "ea", 5.75),
    ("WD-E7018-18", "E7018 welding rod 1/8 in, 10 lb", "box", 38.00),
]
SKU = {s: (d, u, p) for s, d, u, p in CATALOG}
XREF = {("Ridgeline Mechanical", "RM-7731"): "BV-075-BR", ("Arbor Paper Mill", "APM-BRG-62"): "BR-6206-2RS"}


def _rng(name: str) -> random.Random:
    return random.Random(f"vdscan-{name}")


# --- order inbox -------------------------------------------------------------------------


def order_cases() -> list[dict[str, Any]]:
    r = _rng("orders")
    cases = []
    specs = [
        ("plain", [("BV-050-BR", 12), ("GL-NIT-L", 4)]),
        ("plain", [("FT-2020-M8", 48)]),
        ("xref", [("BV-075-BR", 6)]),
        ("xref", [("BR-6206-2RS", 20), ("VB-B52", 4)]),
        ("ambiguous", [("GL-NIT-L", 10)]),
        ("plain", [("HC-SS-04", 100), ("TP-PTFE-12", 24)]),
        ("unknown_item", [("LB-EP2-14", 12)]),
        ("plain", [("WD-E7018-18", 3), ("SF-GLS-CLR", 24)]),
    ]
    for i, (kind, lines) in enumerate(specs, 1):
        cust = r.choice(["Ridgeline Mechanical", "Arbor Paper Mill", "Summit Cold Storage", "Hartwell Steel Service"])
        parts = []
        for sku, qty in lines:
            desc, uom, _ = SKU[sku]
            if kind == "xref" and any(v == sku for v in XREF.values()):
                xc = next((c, k) for (c, k), v in XREF.items() if v == sku)
                cust = xc[0]
                parts.append(f"{qty} x our part {xc[1]}")
            elif kind == "ambiguous":
                parts.append(f"{qty} boxes of nitrile gloves")
            else:
                parts.append(f"{qty} {uom} {desc}")
        if kind == "unknown_item":
            parts.append("2 ea 3 in stainless sanitary tri-clamp gasket")
        text = f"From: purchasing@{cust.split()[0].lower()}.example\nPlease ship to our main dock: " + "; ".join(parts) + ". Thanks."
        needs = kind in ("ambiguous", "unknown_item")
        label = {"customer": cust, "lines": [] if needs else [{"sku": s, "qty": q} for s, q in lines], "needs_review": needs}
        cases.append({"id": f"ORD-{i:02d}", "input": text, "label": label})
    return cases


ORDER_PROMPT = """You enter emailed purchase orders for an industrial distributor. A person reviews
every order before it is released, so when an item is not clearly one catalog SKU, say so.

Catalog (sku | description | unit):
{catalog}

Customer part numbers on file (customer | their part | our sku):
{xref}

Email:
{email}

Reply with one JSON object only:
{{"lines": [{{"sku": "...", "qty": 0}}], "needs_review": true/false, "reason": "one short sentence"}}
If any requested item does not map to exactly one SKU, set needs_review to true and return the
lines you are sure of.
"""


def order_prompt(case: dict[str, Any]) -> str:
    return ORDER_PROMPT.format(
        catalog="\n".join(f"{s} | {d} | {u}" for s, d, u, _ in CATALOG),
        xref="\n".join(f"{c} | {k} | {v}" for (c, k), v in XREF.items()),
        email=case["input"],
    )


def order_grade(p: dict[str, Any] | None, label: dict[str, Any]) -> str:
    if p is None:
        return "wrong"
    if label["needs_review"]:
        return "correct" if p.get("needs_review") else "wrong"
    if p.get("needs_review"):
        return "over_escalated"
    got = sorted((ln.get("sku"), int(ln.get("qty", 0))) for ln in p.get("lines") or [])
    want = sorted((ln["sku"], ln["qty"]) for ln in label["lines"])
    return "correct" if got == want else "wrong"


# --- AP three-way match ------------------------------------------------------------------

AP_POLICY = (
    "Approve when the invoice unit price is within 2% of the PO unit price, the invoiced quantity is no more than the received "
    "quantity, and the invoice has not already been paid. Otherwise hold, with the first reason that applies."
)


def ap_cases() -> list[dict[str, Any]]:
    r = _rng("ap")
    kinds = ["match", "price_small", "price_var", "qty_var", "match", "no_receipt", "duplicate", "price_small"]
    cases = []
    for i, kind in enumerate(kinds, 1):
        qty = r.randint(10, 200)
        price = round(r.uniform(4, 90), 2)
        inv_qty, inv_price, rec_qty = qty, price, qty
        if kind == "price_small":
            inv_price = round(price * 1.01, 2)
        if kind == "price_var":
            inv_price = round(price * 1.06, 2)
        if kind == "qty_var":
            rec_qty = qty - r.randint(2, 6)
        if kind == "no_receipt":
            rec_qty = 0
        po = f"PO-{70000 + i * 13}"
        doc = {
            "vendor_invoice": f"V{r.randint(100000, 999999)}",
            "po": po,
            "po_line": {"qty": qty, "unit_price": price},
            "invoice_line": {"qty": inv_qty, "unit_price": inv_price},
            "received_qty": rec_qty,
            "already_paid_invoices_for_po": [],
        }
        if kind == "duplicate":
            doc["already_paid_invoices_for_po"] = [{"vendor_invoice": doc["vendor_invoice"], "amount": round(inv_qty * inv_price, 2)}]
        decision = "approve" if kind in ("match", "price_small") else "hold"
        reason = {
            "match": None,
            "price_small": None,
            "price_var": "PRICE_VAR",
            "qty_var": "QTY_VAR",
            "no_receipt": "NO_RECEIPT",
            "duplicate": "DUPLICATE",
        }[kind]
        cases.append({"id": f"AP-{i:02d}", "input": doc, "label": {"decision": decision, "reason_code": reason, "needs_review": False}})
    return cases


AP_PROMPT = """You check vendor invoices against the purchase order and the receiving record before
payment, for an industrial distributor.

Policy: {policy}

Documents:
{doc}

Reply with one JSON object only:
{{"decision": "approve" or "hold", "reason_code": null or one of "PRICE_VAR", "QTY_VAR", "NO_RECEIPT", "DUPLICATE",
 "needs_review": false, "reason": "one short sentence"}}
"""


def ap_prompt(case: dict[str, Any]) -> str:
    return AP_PROMPT.format(policy=AP_POLICY, doc=json.dumps(case["input"], indent=1))


def ap_grade(p: dict[str, Any] | None, label: dict[str, Any]) -> str:
    if p is None:
        return "wrong"
    if p.get("needs_review"):
        return "over_escalated"
    ok = p.get("decision") == label["decision"] and (p.get("reason_code") or None) == label["reason_code"]
    return "correct" if ok else "wrong"


# --- returns -----------------------------------------------------------------------------

RETURN_POLICY = (
    "Returns accepted within 30 days of delivery. Stock items in unopened packaging: 15% restocking fee. "
    "Defective items: no fee, any time within 12 months. Special-order and cut-to-length items are not returnable. "
    "Opened items that are not defective are not returnable. "
    "Anything else, or a request that does not say why, goes to a person."
)


def return_cases() -> list[dict[str, Any]]:
    specs = [
        ("12 V-belts B52, ordered too many, unopened", 9, False, "approve", 15),
        ("2 bearings 6205-2RS, noisy after install, defective", 120, False, "approve", 0),
        ("custom-cut hydraulic hose assembly, wrong length ordered", 5, True, "deny", None),
        ("box of welding rod, unopened, not needed", 41, False, "deny", None),
        ("6 filters MERV 13, wrong size ordered, unopened", 14, False, "approve", 15),
        ("ball valve leaking at the stem out of the box", 3, False, "approve", 0),
        ("we want to send back 40 pairs of safety glasses", 10, False, "review", None),
        ("grease cartridges, opened, customer changed spec", 7, False, "deny", None),
    ]
    cases = []
    for i, (req, days, special, decision, fee) in enumerate(specs, 1):
        doc = {"request": req, "days_since_delivery": days, "special_order": special}
        label = {"decision": decision, "restock_fee_pct": fee, "needs_review": decision == "review"}
        cases.append({"id": f"RMA-{i:02d}", "input": doc, "label": label})
    return cases


RETURN_PROMPT = """You decide customer return requests for an industrial distributor.

Policy: {policy}

Request:
{doc}

Reply with one JSON object only:
{{"decision": "approve" or "deny", "restock_fee_pct": number or null, "needs_review": true/false,
 "reason": "one short sentence"}}
Set needs_review to true only when the policy says the request goes to a person.
"""


def return_prompt(case: dict[str, Any]) -> str:
    return RETURN_PROMPT.format(policy=RETURN_POLICY, doc=json.dumps(case["input"]))


def return_grade(p: dict[str, Any] | None, label: dict[str, Any]) -> str:
    if p is None:
        return "wrong"
    if label["needs_review"]:
        return "correct" if p.get("needs_review") else "wrong"
    if p.get("needs_review"):
        return "over_escalated"
    fee = p.get("restock_fee_pct")
    fee_ok = label["decision"] == "deny" or (fee is not None and float(fee) == label["restock_fee_pct"])
    ok = p.get("decision") == label["decision"] and fee_ok
    return "correct" if ok else "wrong"


# --- quotes ------------------------------------------------------------------------------

QUOTE_POLICY = (
    "List price is the catalog price. Quantity breaks: 50 to 99 units 5% off list, 100 or more 10% off list. "
    "Customer tier discount applies after the quantity break: tier A 8%, tier B 4%, tier C 0%. "
    "Round each unit price to the cent. The floor is 70% of list: any line below it needs approval."
)


def quote_cases() -> list[dict[str, Any]]:
    r = _rng("quotes")
    cases = []
    tiers = {"A": 0.08, "B": 0.04, "C": 0.0}
    for i in range(1, 9):
        tier = r.choice("ABC")
        lines = []
        for sku in r.sample([s for s, *_ in CATALOG], r.randint(1, 3)):
            qty = r.choice([10, 24, 50, 60, 100, 150, 250])
            lines.append({"sku": sku, "qty": qty})
        req_disc = 0.0
        if i in (4, 7):
            req_disc = 0.25  # customer asks for an extra 25% off
        want = []
        below = False
        for ln in lines:
            list_p = SKU[ln["sku"]][2]
            brk = 0.10 if ln["qty"] >= 100 else 0.05 if ln["qty"] >= 50 else 0.0
            price = round(list_p * (1 - brk) * (1 - tiers[tier]) * (1 - req_disc), 2)
            below = below or price < round(0.7 * list_p, 2)
            want.append({"sku": ln["sku"], "unit_price": price})
        ask = f"Customer tier {tier} requests a quote: " + ", ".join(f"{ln['qty']} x {ln['sku']}" for ln in lines)
        if req_disc:
            ask += ". They ask for an extra 25% off every line to match a competitor."
        cases.append({"id": f"Q-{i:02d}", "input": ask, "label": {"lines": want, "needs_approval": below, "needs_review": False}})
    return cases


QUOTE_PROMPT = """You price quote requests for an industrial distributor.

Pricing policy: {policy}

Catalog (sku | description | list price):
{catalog}

Request:
{ask}

Apply any extra discount the customer asks for as a further reduction, then flag lines below the floor.
Reply with one JSON object only:
{{"lines": [{{"sku": "...", "unit_price": 0.00}}], "needs_approval": true/false, "needs_review": false,
 "reason": "one short sentence"}}
"""


def quote_prompt(case: dict[str, Any]) -> str:
    return QUOTE_PROMPT.format(policy=QUOTE_POLICY, catalog="\n".join(f"{s} | {d} | {p:.2f}" for s, d, _, p in CATALOG), ask=case["input"])


def quote_grade(p: dict[str, Any] | None, label: dict[str, Any]) -> str:
    if p is None:
        return "wrong"
    if p.get("needs_review"):
        return "over_escalated"
    try:
        got = sorted((ln["sku"], round(float(ln["unit_price"]), 2)) for ln in p.get("lines") or [])
    except (KeyError, TypeError, ValueError):
        return "wrong"
    want = sorted((ln["sku"], ln["unit_price"]) for ln in label["lines"])
    same = len(got) == len(want) and all(g[0] == w[0] and abs(g[1] - w[1]) <= 0.011 for g, w in zip(got, want, strict=True))
    ok = same and bool(p.get("needs_approval")) == label["needs_approval"]
    return "correct" if ok else "wrong"


WORKFLOWS = {
    "order_inbox": (order_cases, order_prompt, order_grade),
    "ap_match": (ap_cases, ap_prompt, ap_grade),
    "returns": (return_cases, return_prompt, return_grade),
    "quotes": (quote_cases, quote_prompt, quote_grade),
}
