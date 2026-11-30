import json

import pytest

from vdscan import cashapp, llm, run, synth, value
from vdscan.workflows import WORKFLOWS

from .fakes import FakeClient


def label_answer(p):
    lab = p["label"]
    return {k: lab[k] for k in ("customer", "applications", "deductions", "on_account", "needs_review")}


@pytest.mark.parametrize("n", [1, 2, 3, 4])
def test_labels_tie_to_payment(n):
    w = synth.build_week(n)
    assert len(w.payments) == 30
    for p in w.payments:
        lab = p["label"]
        total = sum(a["amount"] for a in lab["applications"]) + lab["on_account"]
        assert abs(total - p["amount"]) < 0.011, p["id"]
        if not lab["needs_review"]:
            assert cashapp.guardrails(label_answer(p), p, w) == [], p["id"]


def test_data_is_seeded():
    assert synth.build_week(2).payments == synth.build_week(2).payments


def test_rules_only_match_clean_payments():
    w = synth.build_week(1)
    for p in w.payments:
        m = cashapp.rules_match(p, w)
        if p["label"]["kind"].startswith("clean"):
            assert m is not None and cashapp.grade(m, p["label"]) == "correct"
        else:
            assert m is None, p["id"]


def test_code_table_grows_from_corrections():
    assert synth.learned_codes(1) == {}
    assert synth.learned_codes(2) == {"C003:DC-17": "PRICING", "C012:ALW4": "FREIGHT"}
    w1 = [p for p in synth.build_week(1).payments if p["label"]["kind"] == "custom_code"]
    w3 = [p for p in synth.build_week(3).payments if p["label"]["kind"] == "custom_code"]
    assert all(p["label"]["needs_review"] for p in w1)
    assert [p["label"]["needs_review"] for p in w3] == [True, False, False]  # SS1 is new in week 3


def test_guardrails_block_bad_proposals():
    w = synth.build_week(1)
    p = next(x for x in w.payments if x["label"]["kind"] == "typo_ref")
    good = label_answer(p)
    assert cashapp.guardrails(good, p, w) == []
    short = json.loads(json.dumps(good))
    short["applications"][0]["amount"] -= 10
    assert "does not equal the payment" in cashapp.guardrails(short, p, w)[0]
    other = next(i for i in w.open_invoices if i["customer"] != good["customer"])
    foreign = dict(good, applications=[{"invoice": other["invoice"], "amount": p["amount"]}])
    assert any("belongs to" in e or "exceeds" in e for e in cashapp.guardrails(foreign, p, w))
    c = next(x for x in w.payments if x["label"]["kind"] == "custom_code")
    unmapped = dict(label_answer(c), needs_review=False)
    assert "UNMAPPED deduction must go to review" in cashapp.guardrails(unmapped, c, w)


def test_grade():
    apps = [{"invoice": "INV-1", "amount": 5.0}]
    lab = {"customer": "C001", "applications": apps, "deductions": [], "on_account": 0.0, "needs_review": False}
    assert cashapp.grade(dict(lab), lab) == "correct"
    assert cashapp.grade(dict(lab, needs_review=True), lab) == "over_escalated"
    assert cashapp.grade(dict(lab, customer="C002"), lab) == "wrong"
    assert cashapp.grade(None, lab) == "wrong"
    flagged = dict(lab, needs_review=True)
    assert cashapp.grade({"needs_review": True}, flagged) == "correct"
    assert cashapp.grade(dict(lab), flagged) == "wrong"


def test_pilot_with_perfect_agent_widens_after_two_weeks(monkeypatch, tmp_path):
    monkeypatch.setattr(llm, "RECORDINGS", tmp_path)
    answers = {p["id"]: label_answer(p) for n in (1, 2, 3, 4) for p in synth.build_week(n).payments}
    out = run.pilot(mode="live", client=FakeClient(answers))
    assert [w["decision"] for w in out["weeks"]] == ["HOLD", "WIDEN", "WIDEN", "WIDEN"]
    assert all(w["wrong"] == 0 for w in out["weeks"])
    assert out["weeks"][0]["monthly"]["value_density"] > 0


def test_one_wrong_posting_resets_the_streak(monkeypatch, tmp_path):
    monkeypatch.setattr(llm, "RECORDINGS", tmp_path)
    answers = {p["id"]: label_answer(p) for n in (1, 2, 3, 4) for p in synth.build_week(n).payments}
    w2 = synth.build_week(2)
    typo = next(p for p in w2.payments if p["label"]["kind"] == "po_only")
    wrong = label_answer(typo)
    taken = {a["invoice"] for a in wrong["applications"]}
    other = next(i for i in w2.open_invoices if i["customer"] == wrong["customer"] and i["invoice"] not in taken)
    wrong["applications"] = [{"invoice": other["invoice"], "amount": min(other["amount"], typo["amount"])}]
    wrong["on_account"] = round(typo["amount"] - wrong["applications"][0]["amount"], 2)
    answers[typo["id"]] = wrong
    out = run.pilot(mode="live", client=FakeClient(answers))
    w = out["weeks"][1]
    assert w["wrong"] == 1 and w["decision"] == "HOLD"
    assert out["weeks"][2]["decision"] == "HOLD" and out["weeks"][3]["decision"] == "WIDEN"


def test_value_math_by_hand():
    cfg = {"labor": {"loaded_hourly_usd": 60.0}, "assumptions": {"review_min_per_item": 1.0, "review_catch_rate": 0.5}}
    wf = {"manual_min": 6, "monthly_volume": 4, "error_cost_usd": 100}
    res = [
        {"source": "rules", "outcome": "correct"},
        {"source": "claude", "outcome": "correct", "cost_usd": 0.02},
        {"source": "claude", "outcome": "wrong", "cost_usd": 0.02},
        {"source": "claude", "outcome": "correct", "cost_usd": 0.02},
    ]
    labels = [{}, {"needs_review": False}, {"needs_review": False}, {"needs_review": True}]
    s = value.score(res, labels, wf, cfg)
    m = s["monthly"]
    # today 3 x 6 = 18 min = $18; after 1 + 7 + 7 = 15 min, so $3 saved; review 3 x 1 min = $3;
    # model $0.06; risk 0.5 x 100 = $50
    assert (m["gross_usd"], m["saved_usd"], m["verification_usd"], m["model_usd"], m["risk_usd"]) == (18, 3, 3, 0, 50)
    assert m["net_usd"] == round(3 - 0.06 - 50)
    assert m["value_density"] == round((3 - 0.06 - 50) / (3 + 0.06 + 50), 1)


def test_every_workflow_has_eight_cases():
    for name, (cases_fn, prompt_fn, _) in WORKFLOWS.items():
        cases = cases_fn()
        assert len(cases) == 8, name
        assert all(prompt_fn(c) for c in cases)
    assert len(synth.sample_week().payments) == 8


def test_recordings_cover_the_published_run():
    if not any(llm.RECORDINGS.glob("*.json")):
        pytest.skip("no recordings yet")
    s = run.scan()
    p = run.pilot()
    assert s["ranking"] and len(p["weeks"]) == 4
