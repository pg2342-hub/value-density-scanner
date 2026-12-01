"""Build docs/index.html from results/scan.json and results/pilot.json.

python scripts/build_demo.py [--results results]
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO = "value-density-scanner"

PAGE_CSS = """
.board{margin:32px 0 0;border:1px solid var(--rule);border-radius:16px;background:#f7f7f5;overflow:hidden;scroll-margin-top:24px}
.bar-top{display:flex;flex-wrap:wrap;align-items:center;gap:10px 18px;padding:16px 24px;border-bottom:1px solid var(--rule)}
.bar-top .seg{margin:0}
.cap{margin:0;color:var(--ink-2);font-size:14px}
.vline{display:flex;flex-wrap:wrap;align-items:center;gap:8px 16px;padding:20px 24px 6px}
.vline h2{all:unset;font:400 26px/1.2 var(--serif)}
.vline p{flex-basis:100%;margin:4px 0 0;color:var(--ink-2);font-size:15px;max-width:52em}
.vline p b{color:var(--ink);font-weight:500}
.gate.hold{background:transparent;color:var(--ink);border:1.5px dashed var(--ink)}
.kpis{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;padding:16px 24px}
.kpi{border:1px solid var(--rule);border-radius:12px;background:var(--paper);padding:12px 14px}
.kpi b{display:block;font:400 30px/1.1 var(--serif);font-variant-numeric:tabular-nums}
.kpi span{display:block;color:var(--ink-2);font-size:13px;line-height:1.35;margin-top:4px}
.tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:10px;padding:4px 24px 18px}
.tile{display:flex;flex-direction:column;gap:8px;padding:12px 14px;border:1px solid var(--rule);border-radius:12px;background:var(--paper);
 color:var(--ink);text-align:left;font:inherit;cursor:pointer;transition:border-color .2s,box-shadow .2s}
.tile[aria-expanded=true]{border-color:var(--ink);box-shadow:0 6px 14px -8px rgb(27 26 23/.5)}
.tile .top{display:flex;justify-content:space-between;align-items:baseline;gap:8px}
.tile .rank{font:400 12px/1 var(--mono);color:var(--ink-2)}
.tile .name{font:400 18px/1.2 var(--serif)}
.tile .dens b{font:400 28px/1 var(--serif);font-variant-numeric:tabular-nums}
.tile .dens span,.tile .sub{font-size:13px;color:var(--ink-2)}
.mini{display:grid;grid-template-columns:repeat(8,minmax(0,1fr));gap:3px}
.mini .cell{display:block;min-height:12px;border-radius:3px}
.strip30{display:grid;grid-template-columns:repeat(30,minmax(0,1fr));gap:4px;padding:6px 24px 16px}
.cell.rules{background:var(--rule-soft);border-color:var(--rule)}
.cell.over{background:repeating-linear-gradient(45deg,var(--paper) 0 3px,var(--rule) 3px 5px);border-color:var(--ink-2)}
.detail{border-top:1px solid var(--rule);padding:16px 24px 20px}
.detail h3{margin:0 0 8px;font:400 20px/1.2 var(--serif)}
.hint{margin:0;color:var(--ink-2);font-size:14px}
.legend .rules{background:var(--rule-soft);border-color:var(--rule)}
.legend .over{background:repeating-linear-gradient(45deg,var(--paper) 0 3px,var(--rule) 3px 5px);border-color:var(--ink-2)}
.chart{border:1px solid var(--rule);border-radius:16px;background:#f7f7f5;padding:16px 18px}
.chart svg{display:block;width:100%;height:auto}
.chart text{font-family:var(--sans);fill:var(--ink-2);font-size:12px;font-variant-numeric:tabular-nums}
.chart .big{font-family:var(--serif);fill:var(--ink);font-size:17px}
.formula{font:400 14px/1.6 var(--mono);background:var(--paper);border:1px solid var(--rule);border-radius:12px;padding:14px 16px;overflow-x:auto}
table.t td,table.t th{vertical-align:top}
.scroll{overflow-x:auto}
@media (max-width:1000px){.kpis{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media (max-width:640px){.strip30{grid-template-columns:repeat(15,minmax(0,1fr));padding:6px 18px 14px}.kpis,.tiles{padding-left:18px;padding-right:18px}
 .vline,.bar-top,.detail{padding-left:18px;padding-right:18px}}
"""

LABELS = {
    "cash_application": "Cash application",
    "order_inbox": "Emailed order entry",
    "ap_match": "AP invoice match",
    "returns": "Return requests",
    "quotes": "Quote requests",
}

BODY = """<main>
<div class="head">
<h1>Value density scanner</h1>
<p class="lead">Which back-office workflow should an AI pilot start with? This build runs a Claude agent on a small labeled sample of each of five
workflows at a made-up industrial distributor, counts the staff time it still takes to check the agent's work, and ranks the workflows by
value density: verified improvement per dollar of model cost, review time and risk. Then it runs the top-ranked workflow, quote requests,
as a four-week pilot with staff approving every quote, to show how a pilot tracks that number week by week.</p>
</div>

<section class="board" id="board" aria-labelledby="verdict-h">
  <div class="bar-top">
    <div class="seg" role="radiogroup" aria-label="Which result to show" id="views"></div>
    <p class="cap" id="cap"></p>
  </div>
  <div class="vline" aria-live="polite"><h2 id="verdict-h"></h2><span class="gate" id="gate"></span><p id="takeaway"></p></div>
  <div class="kpis" id="kpis"></div>
  <div id="visual"></div>
  <div class="legend" id="legend"></div>
  <div class="detail" id="detail" aria-live="polite"></div>
</section>

<div class="layout">
<div class="content">
<h2 id="weeks">The pilot week by week</h2>
<p class="point">Each week has 30 quote requests. Portal requests with catalog SKUs are priced by the price matrix, as the ERP does today. The
agent prices the rest, mostly emails that name items by description or by the customer's own part number. Guardrails recompute every line from
the price list, contract prices and stock before a person sees it, so the reviewer only checks that the right items were picked. When staff map a
new customer part number, it goes into the cross-reference table the agent reads the next week. The pilot mix includes requests the scan sample
left out (unmapped part numbers, vague descriptions, items not stocked), which a person still handles, so its value density sits below the scan's.</p>
<div class="chart" id="chart"></div>

<h2 id="math">How value density is counted</h2>
<div class="formula">saved&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;= (staff minutes today - staff minutes with the agent, review and redo included) x loaded wage<br>
loop cost&nbsp;&nbsp;= review minutes x wage + model cost + expected cost of wrong answers that pass review<br>
net&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;= saved - model cost - expected cost of wrong answers<br>
value density = net / loop cost</div>
<p class="note" id="assume"></p>

<h2 id="requests">Every quote request</h2>
<div class="seg" role="radiogroup" aria-label="Week" id="weekseg"></div>
<div class="scroll"><table class="t" id="cases"><thead><tr><th>ID</th><th>Request type</th><th>Handled by</th><th>Result</th></tr></thead><tbody></tbody></table></div>

<h2 id="limits">Limits</h2>
<p class="point">The scan scores eight cases per workflow, so it is a first read that says where to look, not a measurement. Review minutes and the
catch rate are assumptions until a real pilot measures them in week one. Volumes and wages are public benchmarks for a company of this kind, not
any company's own numbers.</p>
</div>

<aside class="side" aria-label="About this build">
  <nav aria-label="On this page"><a href="#board">Result</a><a href="#weeks">The pilot week by week</a><a href="#math">How value density is counted</a>
  <a href="#requests">Every quote request</a><a href="#limits">Limits</a></nav>
  <div><h3>Data</h3><p id="datanote"></p></div>
  <div><h3>Run it yourself</h3><p>Python 3.11 or later. Replays the recorded Claude replies, no key needed.</p>
  <pre>pip install -e ".[dev]"
python -m vdscan.cli all
pytest -q</pre></div>
  <div><a class="pill" href="https://github.com/pg2342-hub/value-density-scanner">Code on GitHub</a></div>
</aside>
</div>
</main>
"""

SCRIPT = r"""<script>
const D = /*DATA*/null;
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const usd = n => (n<0?"-$":"$")+Math.abs(Math.round(n)).toLocaleString("en-US");
const L = D.labels;
let view = "scan", sel = null, tableWeek = 1;
const views = [["scan","Scan"]].concat(D.pilot.weeks.map(w=>["w"+w.week,"Week "+w.week]));
const vseg = document.getElementById("views");
vseg.innerHTML = views.map(([v,t])=>`<button type="button" role="radio" data-v="${v}" aria-checked="${v==view}">${t}</button>`).join("");
vseg.querySelectorAll("button").forEach(b=>b.addEventListener("click",()=>{view=b.dataset.v; sel=null; render();}));
function cellClass(c, needsReview){
  if(c.source=="rules") return "rules";
  if(c.outcome=="correct") return "pass";
  if(c.outcome=="over_escalated"||c.outcome=="blocked") return "over";
  return "crit";
}
const OUT = {correct:"Approved as is", over_escalated:"Sent to staff, did not need to be", blocked:"Blocked by a guardrail, sent to staff",
  blocked_wrong:"Wrong, blocked by a guardrail", wrong:"Wrong answer proposed", to_staff:"Done by staff"};
function outText(c){
  if(c.source=="rules") return "Priced by rules";
  if(c.outcome=="correct" && c.flagged) return "Rightly sent to staff";
  return OUT[c.outcome]||c.outcome;
}
function legend(){
  document.getElementById("legend").innerHTML = (view=="scan"?"":`<span><i class="rules"></i>Priced by rules (today)</span>`)+
   `<span><i class="pass"></i>Approved as is, or rightly sent to staff</span><span><i class="over"></i>Sent to staff, did not need to be</span>`+
   `<span><i class="crit"></i>Wrong answer</span><span>Each square is one case. Select one to read it.</span>`;
}
function kpis(m, extra){
  document.getElementById("kpis").innerHTML = [
    [m.value_density===null?"n/a":m.value_density.toFixed(1)+"x","value density: net per dollar of loop cost"],
    [usd(m.net_usd),"net verified improvement a month"],
    [m.hours_today+" h","staff hours a month today on these items"],
    [m.hours_after+" h", "staff hours a month with the agent, review included"],
  ].concat(extra||[]).map(([b,s])=>`<div class="kpi"><b>${b}</b><span>${s}</span></div>`).join("");
}
function cellHTML(c, i, group){
  const cl = cellClass(c);
  return `<a class="cell ${cl}" href="#" data-g="${group}" data-i="${i}" aria-label="${esc(c.id)}: ${esc(outText(c))}"></a>`;
}
function caseDetail(c){
  const p = c.proposal ? `<pre style="white-space:pre-wrap;font-size:12px;margin:8px 0 0">${esc(JSON.stringify(c.proposal,null,1))}</pre>` : "";
  const why = c.blocked && c.blocked.length ? `<p class="hint">Guardrail: ${esc(c.blocked.join("; "))}</p>` : "";
  return `<h3>${esc(c.id)} <span class="tag">${esc(D.kinds[c.kind]||c.kind||"")}</span></h3>${c.text?`<p class="hint">Request: ${esc(c.text)}</p>`:""}<p class="hint"><b>${esc(outText(c))}</b>${c.reason?". "+esc(c.reason):""}</p>${why}${p}`;
}
function render(){
  vseg.querySelectorAll("button").forEach(b=>b.setAttribute("aria-checked",String(b.dataset.v==view)));
  legend();
  const h=document.getElementById("verdict-h"), g=document.getElementById("gate"), t=document.getElementById("takeaway"), vis=document.getElementById("visual");
  const det=document.getElementById("detail");
  if(view=="scan"){
    const S=D.scan, top=S.ranking[0], tw=S.workflows[top];
    document.getElementById("cap").textContent="Scan of five workflows: eight labeled cases each, one Claude call per case.";
    const all=Object.values(S.workflows), nCases=all.reduce((a,w)=>a+w.cases.length,0), nWrong=all.reduce((a,w)=>a+w.wrong,0);
    h.textContent=`${L[top]} rank first`; g.className="gate go"; g.textContent="RANK 1";
    t.innerHTML=`<b>${L[top]}</b> return <b>${tw.monthly.value_density}x</b> their loop cost, about <b>${usd(tw.monthly.net_usd)}</b> a month net. `+
      `The agent got <b>${nWrong} of ${nCases}</b> cases wrong, so the order comes from the minutes each item takes today, an assumption a pilot measures in week one.`;
    kpis(tw.monthly);
    vis.innerHTML=`<div class="tiles">${S.ranking.map((k,i)=>{const w=S.workflows[k],m=w.monthly;
      return `<button type="button" class="tile" data-w="${k}" aria-expanded="${sel==k}" aria-controls="detail">
      <span class="top"><span class="name">${L[k]}</span><span class="rank">#${i+1}</span></span>
      <span class="dens"><b>${m.value_density===null?"n/a":m.value_density.toFixed(1)+"x"}</b> <span>value density</span></span>
      <span class="sub">${usd(m.net_usd)} net a month, ${m.hours_today} to ${m.hours_after} staff hours</span>
      <span class="mini" aria-hidden="true">${w.cases.map(c=>`<i class="cell ${cellClass(c)}"></i>`).join("")}</span></button>`;}).join("")}</div>`;
    vis.querySelectorAll(".tile").forEach(b=>b.addEventListener("click",()=>{sel=sel==b.dataset.w?null:b.dataset.w; render();}));
    if(sel){const w=S.workflows[sel];
      det.innerHTML=`<h3>${L[sel]}</h3><p class="hint">${w.approved_as_is} of ${w.proposals} proposals approved as is, ${w.wrong} wrong, `+
      `$${w.model_usd_per_item.toFixed(3)} model cost per item. Select the workflow again to close.</p>`+
      `<div class="scroll"><table class="t"><thead><tr><th>Case</th><th>Result</th><th>Agent's reason</th></tr></thead><tbody>`+
      w.cases.map(c=>`<tr><td class="n">${esc(c.id)}</td><td class="v ${c.outcome=="wrong"?"bad crit":c.outcome=="correct"?"ok":""}">${esc(outText(c))}</td><td>${esc((c.proposal||{}).reason||"")}</td></tr>`).join("")+
      `</tbody></table></div>`;}
    else det.innerHTML=`<p class="hint">Select a workflow to see its numbers, or a square to read one case.</p>`;
  } else {
    const n=+view.slice(1), W=D.pilot.weeks.find(w=>w.week==n), m=W.monthly;
    document.getElementById("cap").textContent=`Quote-request pilot, week ${n}: 30 requests. ${W.learned_part_numbers.length} customer part numbers mapped, from setup and earlier corrections.`;
    const widen=W.decision=="WIDEN";
    h.textContent=`Week ${n}`; g.className="gate "+(widen?"go":"hold"); g.textContent=widen?"WIDEN":"HOLD";
    const rule=D.gate;
    t.innerHTML=`<b>${W.approved_as_is} of ${W.proposals}</b> proposals approved as is, <b>${W.wrong}</b> wrong. `+
      `Widening (send clean quotes without waiting for review) needs ${rule.weeks_in_a_row} weeks in a row with no wrong quote and at least ${Math.round(rule.min_approved_as_is*100)}% approved as is.`;
    kpis(m);
    vis.innerHTML=`<div class="strip30" role="group" aria-label="Week ${n}: every quote request">${W.cases.map((c,j)=>cellHTML(c,j,"w"+n)).join("")}</div>`;
    det.innerHTML=`<p class="hint">Select a square to read the request and what the agent quoted.</p>`;
  }
  vis.querySelectorAll(".cell").forEach(a=>a.addEventListener("click",e=>{
    e.preventDefault(); e.stopPropagation();
    const grp=a.dataset.g, i=+a.dataset.i;
    const c = grp.startsWith("w") && view!="scan" ? D.pilot.weeks.find(w=>"w"+w.week==grp).cases[i] : D.scan.workflows[grp].cases[i];
    det.innerHTML=caseDetail(c);
  }));
}
function chart(){
  const W=D.pilot.weeks, w=640, hgt=260, pad=44, bw=64;
  const max=Math.max(...W.map(x=>x.monthly.gross_usd));
  const y=v=>hgt-pad-(v/max)*(hgt-2*pad);
  const gap=(w-2*pad-W.length*bw)/(W.length-1);
  let s=`<svg viewBox="0 0 ${w} ${hgt}" role="img" aria-label="Gross value, loop cost and net per week, monthly projection">`;
  s+=`<line x1="${pad}" x2="${w-pad}" y1="${y(0)}" y2="${y(0)}" stroke="var(--rule)"/>`;
  W.forEach((x,i)=>{const m=x.monthly, x0=pad+i*(bw+gap), cost=m.verification_usd+m.model_usd+m.risk_usd;
    s+=`<rect x="${x0}" y="${y(m.gross_usd)}" width="${bw}" height="${y(0)-y(m.gross_usd)}" fill="var(--green-wash)" stroke="var(--green)"/>`;
    s+=`<rect x="${x0}" y="${y(cost)}" width="${bw}" height="${y(0)-y(cost)}" fill="var(--ink)"/>`;
    s+=`<text class="big" x="${x0+bw/2}" y="${y(m.gross_usd)-8}" text-anchor="middle">${m.value_density.toFixed(1)}x</text>`;
    s+=`<text x="${x0+bw/2}" y="${y(0)+16}" text-anchor="middle">Week ${x.week}</text>`;
    s+=`<text x="${x0+bw/2}" y="${y(0)+31}" text-anchor="middle">${usd(m.net_usd)} net</text>`;});
  s+=`</svg>`;
  document.getElementById("chart").innerHTML=s+`<div class="legend" style="border:0;padding:8px 0 0"><span><i style="background:var(--green-wash);border-color:var(--green)"></i>Staff time the agent's items take today (gross)</span><span><i class="crit"></i>Loop cost: review time, model, risk</span><span>Number on top: value density</span></div>`;
}
function table(){
  const ws=document.getElementById("weekseg");
  ws.innerHTML=D.pilot.weeks.map(w=>`<button type="button" role="radio" data-w="${w.week}" aria-checked="${w.week==tableWeek}">Week ${w.week}</button>`).join("");
  ws.querySelectorAll("button").forEach(b=>b.addEventListener("click",()=>{tableWeek=+b.dataset.w; table();}));
  const W=D.pilot.weeks.find(w=>w.week==tableWeek);
  document.querySelector("#cases tbody").innerHTML=W.cases.map(c=>`<tr><td class="n">${esc(c.id)}</td><td>${esc(D.kinds[c.kind]||c.kind)}</td>`+
    `<td>${c.source=="rules"?"Rules":"Claude, then staff"}</td><td class="v ${c.outcome=="wrong"?"bad crit":c.outcome=="correct"?"ok":""}">${esc(outText(c))}</td></tr>`).join("");
}
document.getElementById("assume").textContent=D.assume;
document.getElementById("datanote").textContent=D.datanote;
render(); chart(); table();
</script>"""

KINDS = {
    "portal": "Portal request, catalog SKUs",
    "email_sku": "Email with catalog SKUs",
    "description": "Email describing the items",
    "part_number": "Customer's own part number",
    "contract": "Customer with contract prices",
    "extra_ok": "Asks for 10% extra off",
    "extra_floor": "Asks for 25% extra off",
    "backorder": "More than stock on hand",
    "ambiguous": "Item could be more than one SKU",
    "not_stocked": "Item not in the catalog",
}


def flag_cases(cases: list[dict], labels: list[dict]) -> None:
    for c, lab in zip(cases, labels, strict=True):
        c["flagged"] = bool(lab.get("needs_review"))


def build(results: Path) -> str:
    sys.path.insert(0, str(ROOT))
    from vdscan import quotes, synth  # noqa: PLC0415
    from vdscan.value import load_config  # noqa: PLC0415
    from vdscan.workflows import WORKFLOWS  # noqa: PLC0415

    scan = json.loads((results / "scan.json").read_text())
    pilot = json.loads((results / "pilot.json").read_text())
    flag_cases(scan["workflows"]["cash_application"]["cases"], [p["label"] for p in synth.sample_week().payments])
    for name, (cases_fn, _, _) in WORKFLOWS.items():
        flag_cases(scan["workflows"][name]["cases"], [c["label"] for c in cases_fn()])
    for w in pilot["weeks"]:
        reqs = quotes.build_week(w["week"]).requests
        flag_cases(w["cases"], [r["label"] for r in reqs])
        for c, r in zip(w["cases"], reqs, strict=True):
            c["text"] = r["text"]
    cfg = load_config()
    a = cfg["assumptions"]
    data = {
        "scan": scan,
        "pilot": pilot,
        "labels": LABELS,
        "kinds": KINDS,
        "gate": cfg["pilot_gate"],
        "assume": f"Quote requests use a loaded wage of ${cfg['workflows']['quotes']['loaded_hourly_usd']:.2f} an hour "
        f"({cfg['workflows']['quotes']['basis'].split('. ')[0]}); each workflow's wage is in data/company.json. "
        f"Review takes {a['review_min_per_item']:g} minute per proposal and catches {round(a['review_catch_rate'] * 100)}% of wrong ones "
        "(assumptions a pilot measures in week one). Volumes, minutes and error costs per workflow, with sources, are in data/company.json.",
        "datanote": "All customers, prices, quote requests and cases are synthetic and seeded. Wages come from BLS; volumes, minutes and error "
        "costs are assumptions checked against public benchmarks (sources in data/company.json). Every agent answer is a recorded "
        "Claude reply, replayed here.",
    }
    css = (ROOT / "scripts" / "_starter.css").read_text()
    page = (
        '<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">\n'
        "<title>Value density scanner</title>\n"
        '<meta name="description" content="Ranks back-office workflows by verified improvement per dollar of model, review and risk cost, '
        'then pilots a quote-request agent with staff approving every quote.">\n'
        f"<style>{css}{PAGE_CSS}</style></head><body>{BODY}"
        + SCRIPT.replace("/*DATA*/null", json.dumps(data, separators=(",", ":")).replace("</", "<\\/"))
        + "</body></html>"
    )
    return page


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", default=str(ROOT / "results"))
    ap.add_argument("--out", default=str(ROOT / "docs" / "index.html"))
    args = ap.parse_args()
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(build(Path(args.results)))
    (out.parent / ".nojekyll").write_text("")
    subprocess.run([sys.executable, str(ROOT / "scripts" / "demo_chrome.py"), str(out), "--repo", REPO], check=True)
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
