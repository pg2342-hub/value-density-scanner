# value-density-scanner

[![ci](https://github.com/pg2342-hub/value-density-scanner/actions/workflows/ci.yml/badge.svg)](https://github.com/pg2342-hub/value-density-scanner/actions/workflows/ci.yml)

Demo page: https://pranavgudise.dev/value-density-scanner/

Which back-office workflow should an AI pilot start with? This repo answers that for a made-up industrial MRO distributor in two steps.

1. **Scan.** A Claude agent works a small labeled sample of five workflows (cash application, emailed order entry, AP invoice match, return requests, quote requests). Each answer is graded against its label. The scan then counts what the agent's work still costs: the minutes a person needs to check or redo it, the model cost, and the expected cost of a wrong answer that slips past review. Workflows are ranked by **value density**, the verified improvement per dollar of that loop cost.
2. **Pilot.** The top-ranked workflow, quote requests, runs for four simulated weeks of 30 requests each, with staff approving every quote. Portal requests with catalog SKUs are priced by the price matrix, as an ERP does today. Claude prices the rest: emails with SKUs, emails that describe the items, the customer's own part numbers, contract-price customers, requests for an extra discount, quantities beyond stock on hand, and requests a person should handle (an unmapped part number, a description that fits more than one item, an item not in the catalog). Guardrails recompute every line from the price list, contract prices and stock, and block any quote priced above policy, discounted past policy without approval, below the 70% floor without an approval flag, or with the wrong backorder status. The reviewer is left to check that the right items were picked. When staff map a new customer part number, it goes into the cross-reference table the agent reads the next week. The cash-application pipeline (`vdscan/cashapp.py`) stays in the scan.

## Value density

```
saved          = (staff minutes today - staff minutes with the agent, review and redo included) x loaded wage
loop cost      = review minutes x wage + model cost + expected cost of wrong answers that pass review
net            = saved - model cost - expected cost of wrong answers
value density  = net / loop cost
```

## Recorded run (claude-opus-5-5)

| | Cases | Wrong | Value density | Net a month |
|---|---|---|---|---|
| Quote requests | 8 | 0 | 8.8x | $6,906 |
| Return requests | 8 | 0 | 7.7x | $1,191 |
| Cash application | 8 (3 matched by rules) | 0 | 5.1x | $5,565 |
| Emailed order entry | 8 | 0 | 4.9x | $10,546 |
| AP invoice match | 8 | 0 | 4.9x | $8,685 |

With no wrong answers on the sample, the order comes from the minutes each item takes today, which is an assumption. The quote-request pilot: 84 of 84 agent-handled requests right over four weeks (21 a week, the other 9 priced by the portal), no wrong quotes, value density 6.0x in week 1, 6.5x in week 2 and 6.9x from week 3 as the part-number table learned from staff corrections; HOLD in week 1, WIDEN from week 2 (the plan makes the widen call at week 4, after two passing weeks). The pilot sits below the scan's 8.8x because its mix includes requests a person still handles (unmapped part numbers, descriptions that fit more than one item, items not in the catalog).

Items rules already handle today count on neither side. A pilot week passes when no wrong quote reaches review and at least 85% of proposals are approved as is; two passing weeks in a row move the decision from HOLD to WIDEN (clean quotes go out without waiting for review). All of this is in `data/company.json` and `vdscan/value.py`.

## Run it

```bash
pip install -e ".[dev]"
python -m vdscan.cli all          # replays the recorded Claude replies, no key needed
pytest -q

pip install -e ".[claude]"; export ANTHROPIC_API_KEY=...
python -m vdscan.cli all --mode record   # calls Claude for anything not yet recorded
python scripts/build_demo.py
```

The manual `record` workflow does the same in GitHub Actions with the `ANTHROPIC_API_KEY` secret, commits `recordings/`, `results/` and `docs/`, and reruns CI.

## Data

- Customers, invoices, payments, orders, vendor invoices, return requests and quote requests are synthetic and seeded (`vdscan/synth.py`, `vdscan/workflows.py`, `vdscan/quotes.py`).
- Wages are BLS medians (May 2025) loaded by the BLS wage share of compensation (June 2026). Volumes, minutes per item and error costs are assumptions, checked against the public benchmarks listed in `data/company.json`.
- Review minutes per proposal and the reviewer's catch rate are assumptions a real pilot measures in week one.

## Limits

- Eight cases per workflow is a first read on where to look, not a measurement.
- The scan's dollar figures move with the assumptions in `data/company.json`; change them and rerun to see the ranking shift.
