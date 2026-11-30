import json

import pytest

from vdscan import quotes, run

from .fakes import FakeClient


def label_answer(r):
    lab = r["label"]
    return {k: lab[k] for k in ("customer", "lines", "needs_approval", "needs_review")}


@pytest.mark.parametrize("n", [1, 2, 3, 4])
def test_labels_pass_guardrails(n):
    w = quotes.build_week(n)
    assert len(w.requests) == 30
    for r in w.requests:
        assert quotes.guardrails(label_answer(r), r) == [], r["id"]


def test_data_is_seeded():
    assert quotes.build_week(3).requests == quotes.build_week(3).requests


def test_rules_only_price_portal_requests():
    for r in quotes.build_week(1).requests:
        q = quotes.rules_quote(r)
        if r["label"]["kind"] == "portal":
            assert q is not None and quotes.grade(q, r["label"]) == "correct"
        else:
            assert q is None, r["id"]


def test_pricing_policy():
    # tier B (4%), 100+ break (10%): 14.80 x 0.9 x 0.96
    assert quotes.standard_price("C022", "BV-050-BR", 100) == 12.79
    # contract price replaces breaks and tier
    assert quotes.standard_price("C008", "GL-NIT-L", 500) == 9.10
    # 25% extra on top lands below the 70% floor
    assert quotes.below_floor("BV-050-BR", quotes.standard_price("C022", "BV-050-BR", 100, 0.25))


def test_part_number_table_grows_from_corrections():
    assert set(quotes.learned_xref(1)) == set(quotes.SEED_XREF)
    assert ("C022", "WPV-0412") in quotes.learned_xref(2)
    w1 = [r for r in quotes.build_week(1).requests if r["label"]["kind"] == "part_number"]
    w2 = [r for r in quotes.build_week(2).requests if r["label"]["kind"] == "part_number"]
    assert sum(r["label"]["needs_review"] for r in w1) == 3
    assert sum(r["label"]["needs_review"] for r in w2) == 2


def test_guardrails_block_bad_quotes():
    w = quotes.build_week(1)
    r = next(x for x in w.requests if x["label"]["kind"] == "email_sku")
    good = label_answer(r)
    high = json.loads(json.dumps(good))
    high["lines"][0]["unit_price"] += 1
    assert "above the policy price" in quotes.guardrails(high, r)[0]
    cut = json.loads(json.dumps(good))
    cut["lines"][0]["unit_price"] = round(cut["lines"][0]["unit_price"] * 0.8, 2)
    assert any("without approval" in m for m in quotes.guardrails(cut, r))
    bo = json.loads(json.dumps(good))
    bo["lines"][0]["backorder"] = True
    assert any("backorder" in m for m in quotes.guardrails(bo, r))
    floor = next(x for x in w.requests if x["label"]["kind"] == "extra_floor")
    unflagged = dict(label_answer(floor), needs_approval=False)
    assert any("below the floor" in m for m in quotes.guardrails(unflagged, floor))


def test_grading():
    r = next(x for x in quotes.build_week(1).requests if x["label"]["kind"] == "ambiguous")
    assert quotes.grade({"needs_review": True}, r["label"]) == "correct"
    assert quotes.grade({"customer": r["customer"], "lines": [{"sku": "VB-A48", "qty": 4, "unit_price": 12.1}]}, r["label"]) == "wrong"
    s = next(x for x in quotes.build_week(1).requests if x["label"]["kind"] == "email_sku")
    assert quotes.grade({"needs_review": True}, s["label"]) == "over_escalated"


def _fake_for(weeks, wrong_id=None):
    answers = {}
    for n in weeks:
        for r in quotes.build_week(n).requests:
            answers[r["id"]] = label_answer(r)
    if wrong_id:
        # The wrong item, priced correctly for that item: guardrails pass it, the reviewer must catch it.
        r = next(x for n in weeks for x in quotes.build_week(n).requests if x["id"] == wrong_id)
        a = json.loads(json.dumps(answers[wrong_id]))
        ln = a["lines"][0]
        ln["sku"] = next(s for s in sorted(quotes.STOCK) if s != ln["sku"] and quotes.STOCK[s] >= ln["qty"])
        ln["unit_price"] = quotes.standard_price(r["customer"], ln["sku"], ln["qty"])
        answers[wrong_id] = a
    return FakeClient(answers)


def test_pilot_widens_after_two_clean_weeks():
    out = run.pilot(mode="live", client=_fake_for((1, 2, 3, 4)))
    assert [w["decision"] for w in out["weeks"]] == ["HOLD", "WIDEN", "WIDEN", "WIDEN"]
    assert all(w["wrong"] == 0 for w in out["weeks"])
    assert out["weeks"][0]["today_rules_matched"] == 9
    dens = [w["monthly"]["value_density"] for w in out["weeks"]]
    assert dens[0] < dens[-1]


def test_a_wrong_quote_resets_the_streak():
    w2 = quotes.build_week(2).requests
    bad = next(r["id"] for r in w2 if r["label"]["kind"] == "description")
    out = run.pilot(mode="live", client=_fake_for((1, 2, 3, 4), wrong_id=bad))
    assert [w["decision"] for w in out["weeks"]] == ["HOLD", "HOLD", "HOLD", "WIDEN"]
    assert out["weeks"][1]["wrong"] == 1


def test_guardrails_catch_a_wrong_item_left_at_the_old_price():
    w = quotes.build_week(1)
    r = next(x for x in w.requests if x["label"]["kind"] == "description")
    a = label_answer(r)
    a["lines"][0]["sku"] = "WD-E7018-18" if a["lines"][0]["sku"] != "WD-E7018-18" else "HC-SS-04"
    assert quotes.guardrails(a, r)
