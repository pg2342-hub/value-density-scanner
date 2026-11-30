"""Value density: verified improvement per dollar the loop costs.

For each item the agent touches, compare staff minutes today with staff minutes after the
agent (the review of every proposal, redoing wrong ones, and the exceptions people still do
by hand). The loop's cost is the review time, the model, and the expected cost of a wrong
posting that slips past review:

    saved         = (minutes today - minutes after) x loaded wage
    loop cost     = review minutes x wage + model cost + expected escaped-error cost
    net           = saved - model cost - expected escaped-error cost   (review is already inside "minutes after")
    value density = net / loop cost      (dollars of verified improvement per dollar the loop costs)

Items that rules already handle today count on neither side.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

CONFIG = Path(__file__).resolve().parent.parent / "data" / "company.json"


def load_config() -> dict[str, Any]:
    return json.loads(CONFIG.read_text())


def item_minutes(outcome: str, manual: float, review: float) -> float:
    """Staff minutes for one item the agent touched, by outcome."""
    return {
        "correct": review,  # proposal approved as is (a correctly flagged exception is handled below)
        "over_escalated": manual,
        "blocked": manual,
        "blocked_wrong": manual,
        "wrong": manual + review,  # read, rejected, redone by hand
        "to_staff": manual,
    }[outcome]


def score(results: list[dict[str, Any]], labels: list[dict[str, Any]], wf: dict[str, Any], cfg: dict[str, Any]) -> dict[str, Any]:
    """results/labels: one per sample item. Returns per-item averages and a monthly projection."""
    a = cfg["assumptions"]
    wage = wf.get("loaded_hourly_usd", cfg["labor"]["loaded_hourly_usd"])
    manual = wf["manual_min"]
    review = a["review_min_per_item"]
    catch = a["review_catch_rate"]
    n = len(results)
    touched = [(r, lab) for r, lab in zip(results, labels, strict=True) if r.get("source", "claude") != "rules"]
    counts: dict[str, int] = {}
    staff_min = today_min = review_min = model = risk = 0.0
    for r, lab in touched:
        o = r["outcome"]
        counts[o] = counts.get(o, 0) + 1
        today_min += manual
        review_min += review
        if o == "correct" and lab.get("needs_review"):
            staff_min += manual + review  # flagged exception: a person still does it, after reading the flag
        else:
            staff_min += item_minutes(o, manual, review)
        model += r.get("cost_usd", 0.0)
        if o == "wrong":
            risk += (1 - catch) * wf["error_cost_usd"]
    scale = wf["monthly_volume"] / n if n else 0.0
    gross = today_min / 60 * wage * scale
    saved = (today_min - staff_min) / 60 * wage * scale
    verify = review_min / 60 * wage * scale
    model_m = model * scale
    risk_m = risk * scale
    loop_cost = verify + model_m + risk_m
    net = saved - model_m - risk_m
    proposals = [r for r, lab in touched if r["outcome"] in ("correct", "wrong") and not lab.get("needs_review")]
    return {
        "sample_items": n,
        "rules_items": n - len(touched),
        "agent_items": len(touched),
        "outcomes": counts,
        "approved_as_is": sum(r["outcome"] == "correct" for r in proposals),
        "proposals": len(proposals),
        "wrong": counts.get("wrong", 0),
        "monthly": {
            "items": wf["monthly_volume"],
            "agent_items": round(len(touched) * scale),
            "hours_today": round(today_min / 60 * scale, 1),
            "hours_after": round(staff_min / 60 * scale, 1),
            "gross_usd": round(gross),
            "saved_usd": round(saved),
            "verification_usd": round(verify),
            "model_usd": round(model_m),
            "risk_usd": round(risk_m),
            "net_usd": round(net),
            "value_density": round(net / loop_cost, 1) if loop_cost else None,
        },
        "model_usd_per_item": round(model / len(touched), 4) if touched else 0.0,
    }
