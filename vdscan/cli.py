"""python -m vdscan.cli scan|pilot|all [--mode replay|record|live] [--out out/]"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from . import run


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="vdscan")
    ap.add_argument("command", choices=["scan", "pilot", "all"])
    ap.add_argument("--mode", default="replay", choices=["replay", "record", "live"])
    ap.add_argument("--out", default="out")
    args = ap.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    if args.command in ("scan", "all"):
        s = run.scan(args.mode)
        (out / "scan.json").write_text(json.dumps(s, indent=1))
        print("Value density ranking (monthly projection from 8 sample cases per workflow):")
        for name in s["ranking"]:
            m = s["workflows"][name]["monthly"]
            hours = f"{m['hours_today']:>6} -> {m['hours_after']:>6}"
            print(f"  {name:18} density {m['value_density']!s:>6}  net ${m['net_usd']:>8,}  hours {hours}")
    if args.command in ("pilot", "all"):
        p = run.pilot(args.mode)
        (out / "pilot.json").write_text(json.dumps(p, indent=1))
        print("Cash-application pilot, staff approve every posting:")
        for w in p["weeks"]:
            m = w["monthly"]
            print(
                f"  week {w['week']}: approved as is {w['approved_as_is']}/{w['proposals']}, wrong {w['wrong']}, "
                f"density {m['value_density']}, net ${m['net_usd']:,}/mo -> {w['decision']}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
