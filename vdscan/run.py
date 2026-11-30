"""Runs the scanner (five workflows, eight cases each) and the four-week quote-request pilot."""

from __future__ import annotations

from typing import Any

from . import cashapp, llm, quotes, synth
from .value import load_config, score
from .workflows import WORKFLOWS


def scan(mode: str = "replay", client: Any = None) -> dict[str, Any]:
    cfg = load_config()
    out: dict[str, Any] = {"workflows": {}}
    # Cash application: the 8-payment sample, rules first, then the agent.
    week = synth.sample_week()
    res = cashapp.run_week(week, mode, client)
    labels = [p["label"] for p in week.payments]
    out["workflows"]["cash_application"] = {"cases": _cases(res), **score(res, labels, cfg["workflows"]["cash_application"], cfg)}
    for name, (cases_fn, prompt_fn, grade_fn) in WORKFLOWS.items():
        res, labels = [], []
        for case in cases_fn():
            rec = llm.call(prompt_fn(case), mode=mode, client=client)
            p = llm.parse_json(rec["text"])
            res.append(
                {
                    "id": case["id"],
                    "source": "claude",
                    "outcome": grade_fn(p, case["label"]),
                    "proposal": p,
                    "cost_usd": rec["cost_usd"],
                    "latency_s": rec["latency_s"],
                }
            )
            labels.append(case["label"])
        out["workflows"][name] = {"cases": _cases(res), **score(res, labels, cfg["workflows"][name], cfg)}
    ranked = sorted(out["workflows"], key=lambda k: out["workflows"][k]["monthly"]["value_density"] or -1e9, reverse=True)
    out["ranking"] = ranked
    return out


def _cases(res: list[dict[str, Any]]) -> list[dict[str, Any]]:
    keep = ("id", "kind", "source", "outcome", "blocked", "cost_usd", "latency_s", "reason", "proposal")
    return [{k: r[k] for k in keep if k in r} for r in res]


def pilot(mode: str = "replay", client: Any = None, weeks: tuple[int, ...] = (1, 2, 3, 4)) -> dict[str, Any]:
    cfg = load_config()
    wf = cfg["workflows"]["quotes"]
    gate = cfg["pilot_gate"]
    out: dict[str, Any] = {"workflow": "quotes", "weeks": []}
    streak = 0
    for n in weeks:
        week = quotes.build_week(n)
        labels = [r["label"] for r in week.requests]
        res = quotes.run_week(week, mode, client)
        today = quotes.run_week(week, rules_only=True)
        s = score(res, labels, wf, cfg)
        approved_rate = s["approved_as_is"] / s["proposals"] if s["proposals"] else 0.0
        passed = s["wrong"] <= gate["max_wrong_reaching_review"] and approved_rate >= gate["min_approved_as_is"]
        streak = streak + 1 if passed else 0
        out["weeks"].append(
            {
                "week": n,
                "learned_part_numbers": sorted(f"{c}:{cpn}" for c, cpn in quotes.learned_xref(n)),
                "today_rules_matched": sum(r["source"] == "rules" for r in today),
                "cases": _cases(res),
                "approved_as_is_rate": round(approved_rate, 3),
                "week_passed": passed,
                "streak": streak,
                "decision": "WIDEN" if streak >= gate["weeks_in_a_row"] else "HOLD",
                "latency_s_mean": round(sum(r["latency_s"] for r in res if r["source"] == "claude") / max(1, s["agent_items"]), 2),
                **s,
            }
        )
    return out
