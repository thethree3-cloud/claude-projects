"""One-page HTML reports: a pilot report for Gate 1 / Gate 2 meetings, and a
portfolio summary for leaders.

Every number comes from scorecard.build(), the same dictionary the CLI prints,
so the page and the terminal can't disagree.

Safety, as in Project 19's report: titles, reasons and notes are typed by
people and can contain anything, including HTML. Every value is escaped; a
Content-Security-Policy with a per-page nonce allows only the page's own
<style> and no scripts at all; nothing is loaded from the network.
"""

import html
import secrets
from pathlib import Path

import db
import lifecycle as lc
import metrics
import scorecard
from rules import num, pct

DEFAULT_DIR = Path(__file__).resolve().parent / "data" / "reports"

OUTCOME = {"scale": ("Scale", "good"), "change": ("Change", "warn"), "stop": ("Stop", "bad"),
           "measure_more": ("Measure more", "info")}
STATUS_WORDS = {"idea": "Idea", "submitted": "At Gate 1", "needs_info": "Needs info", "rejected": "Rejected",
                "approved": "Approved", "baseline_set": "Baseline set", "pilot_running": "Pilot running",
                "results_in": "At Gate 2", "scaled": "Scaled", "stopped": "Stopped", "handed_off": "Handed off"}
STATUS_TONE = {"rejected": "bad", "stopped": "bad", "scaled": "good", "handed_off": "good",
               "results_in": "warn", "needs_info": "warn"}

CSS = """
:root{--bg:#fff;--fg:#1f2328;--muted:#5d6670;--line:#d8dee4;--card:#f6f8fa;
--good:#1a7f37;--warn:#9a6700;--bad:#cf222e;--info:#0969da;--bar:#8c959f}
@media (prefers-color-scheme:dark){:root{--bg:#0d1117;--fg:#e6edf3;--muted:#9198a1;--line:#30363d;
--card:#161b22;--good:#3fb950;--warn:#d29922;--bad:#f85149;--info:#4493f8;--bar:#6e7681}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);
font:15px/1.55 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
main{max-width:920px;margin:0 auto;padding:28px 20px 56px}
h1{font-size:25px;margin:0 0 6px;line-height:1.25}
h2{font-size:17px;margin:28px 0 10px;padding-bottom:6px;border-bottom:1px solid var(--line)}
h2 small{font-weight:400;color:var(--muted);font-size:13px}
p{margin:6px 0}.muted{color:var(--muted)}.small{font-size:12.5px}
.pill{display:inline-block;font-size:12px;font-weight:600;border-radius:999px;padding:1px 10px;
border:1px solid currentColor;margin-right:6px;white-space:nowrap}
.good{color:var(--good)}.warn{color:var(--warn)}.bad{color:var(--bad)}.info{color:var(--info)}
.meta{display:flex;flex-wrap:wrap;gap:4px 18px;color:var(--muted);font-size:13.5px;margin-top:6px}
.meta b{color:var(--fg);font-weight:600}
.rec{border:1px solid var(--line);border-left:5px solid var(--info);border-radius:8px;background:var(--card);
padding:12px 16px;margin:18px 0}
.rec.good{border-left-color:var(--good)}.rec.warn{border-left-color:var(--warn)}.rec.bad{border-left-color:var(--bad)}
.rec .head{font-size:18px;font-weight:700}.rec .because{color:var(--fg);margin-top:4px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(128px,1fr));gap:10px;margin:10px 0}
.tile{border:1px solid var(--line);border-radius:8px;padding:10px 12px;background:var(--card)}
.tile .v{font-size:21px;font-weight:700;font-variant-numeric:tabular-nums}
.tile .k{font-size:12.5px;color:var(--muted)}
table{border-collapse:collapse;width:100%;font-size:13.5px;margin:6px 0}table.narrow{width:auto;min-width:320px}
th,td{border-bottom:1px solid var(--line);padding:6px 8px;text-align:left;vertical-align:top}
th{font-weight:600;color:var(--muted);font-size:12.5px}th.n{text-align:right}td.nw,th{white-space:nowrap}td.n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.bars{margin:4px 0 0}.bar{display:flex;align-items:center;gap:8px;font-size:12.5px;margin:2px 0}
.bar span.l{width:52px;color:var(--muted)}rect.base{fill:var(--bar)}rect.pil{fill:var(--info)}
dl{display:grid;grid-template-columns:150px 1fr;gap:4px 14px;margin:6px 0}dt{color:var(--muted)}dd{margin:0}
ul.check{list-style:none;padding:0;margin:6px 0}ul.check li{margin:3px 0}
.yes::before{content:"\\2713  ";color:var(--good);font-weight:700}.no::before{content:"\\2717  ";color:var(--bad);font-weight:700}
.stage{display:grid;grid-template-columns:repeat(auto-fit,minmax(118px,1fr));gap:8px;margin:10px 0}
.stage div{border:1px solid var(--line);border-radius:8px;padding:8px 10px;background:var(--card)}
.stage b{display:block;font-size:20px}.stage span{font-size:12.5px;color:var(--muted)}
.quote{border-left:3px solid var(--line);padding:2px 12px;margin:6px 0}
footer{margin-top:36px;color:var(--muted);font-size:12.5px;border-top:1px solid var(--line);padding-top:10px}
@media print{body{font-size:12.5px}main{padding:0;max-width:none}.rec,.tile,tr{break-inside:avoid}
h2{break-after:avoid}}
"""


def esc(value):
    return html.escape("" if value is None else str(value), quote=True)


def money(x):
    return "n/a" if x is None else f"${x:,.0f}"


def _page(title, body, nonce):
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'nonce-{nonce}'; base-uri 'none'; form-action 'none'">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<title>{esc(title)}</title>
<style nonce="{nonce}">{CSS}</style></head>
<body><main>
{body}
</main></body></html>
"""


def _status_pill(status):
    return f'<span class="pill {STATUS_TONE.get(status, "info")}">{esc(STATUS_WORDS.get(status, status))}</span>'


def _change(m):
    if m["kind"] == "primary":
        g = m["improvement"]
        if g is None:
            return '<span class="muted">n/a</span>'
        return f'<span class="good">{pct(g)} better</span>' if g > 0 else f'<span class="bad">{pct(-g)} worse</span>' \
            if g < 0 else "no change"
    w = m.get("worsening")
    if w is None:
        return '<span class="muted">n/a</span>'
    return '<span class="good">held</span>' if w == 0 else f'<span class="warn">{pct(w)} worse</span>'


def _bars(m):
    """Baseline and pilot means as two bars on the same scale. Width is the only encoding.

    SVG width attributes, not style="width:...": the page's CSP blocks inline styles."""
    b, p = m["baseline"]["mean"], m["pilot"]["mean"]
    if b is None or p is None or max(b, p) <= 0:
        return ""
    top = max(b, p)
    rows = []
    for label, value, cls in (("before", b, "base"), ("pilot", p, "pil")):
        w = max(value / top * 240, 1)
        rows.append(f'<div class="bar"><span class="l">{label}</span>'
                    f'<svg width="{w:.0f}" height="10" aria-hidden="true"><rect class="{cls}" width="{w:.0f}" height="10" rx="3"/></svg>'
                    f'{esc(num(value))}</div>')
    return '<div class="bars">' + "".join(rows) + "</div>"


def _round_history(conn, card):
    """Primary-metric mean per pilot round, when there was more than one round."""
    primary = card["primary"]
    if primary is None or card["round"] < 2:
        return ""
    rows = []
    for r in range(1, card["round"] + 1):
        s = metrics.summary(db.values(conn, primary["id"], "pilot", r))
        rows.append(f'<tr><td>Round {r}</td><td class="n">{esc(num(s["mean"]))} {esc(primary["unit"])}</td>'
                    f'<td class="n">{s["n"]}</td></tr>')
    return ("<h3 class=\"small muted\">Primary metric by round</h3><table class=narrow><tr><th>Round</th>"
            "<th class=n>Mean</th><th class=n>Samples</th></tr>" + "".join(rows) + "</table>")


def render_pilot(conn, pilot_id):
    card = scorecard.build(conn, pilot_id)
    p, s, rec = card["pilot"], card["settings"], card["recommendation"]
    nonce = secrets.token_urlsafe(16)
    out = [f"<header><p class=\"muted small\">AI pilot report · #{p['id']}</p>",
           f"<h1>{esc(p['title'])}</h1>",
           f"<div class=\"meta\">{_status_pill(p['status'])}<span>Round <b>{card['round']}</b></span>"
           f"<span>Team <b>{esc(p['team'] or '-')}</b></span><span>Tool <b>{esc(p['tool'] or '-')}</b></span>"
           f"<span>Data <b>{esc(p['data_sensitivity'] or '-')}</b></span>"
           f"<span>Volume <b>{esc(num(p['volume_per_week']) if p['volume_per_week'] is not None else '-')}</b> per week</span>"
           "</div></header>"]

    measured = card["primary"] is not None and card["primary"]["pilot"]["n"] > 0
    if measured or p["status"] in ("results_in", "scaled", "stopped", "handed_off"):
        word, tone = OUTCOME[rec["outcome"]]
        label = "Rules recommend" if p["status"] in ("pilot_running", "results_in") else "Rules said"
        out.append(f'<section class="rec {tone}"><div class="head"><span class="{tone}">{label}: {esc(word)}</span>'
                   f' <span class="muted small">({esc(rec["rule"])})</span></div>'
                   f'<p class="because">{esc(rec["because"])}</p></section>')

    import writeup as _writeup
    w = _writeup.latest(conn, pilot_id)
    if w:
        c = w["content"]
        out.append('<h2>Summary <small>written by Claude, checked by code</small></h2>'
                   f'<p><b>{esc(c["headline"])}</b></p>')
        for key, label in (("what_we_tried", "What we tried"), ("results", "Results"), ("guardrail", "Quality"),
                           ("decision", "Decision")):
            if c[key]:
                out.append(f"<p><span class=muted>{label}:</span> {esc(c[key])}</p>")
        if c["next_steps"]:
            out.append("<ul>" + "".join(f"<li>{esc(x)}</li>" for x in c["next_steps"]) + "</ul>")
        out.append(f"<p class='muted small'>{esc(w['model'] or '')} · {esc(w['created_at'][:10])}"
                   + (f" · the checker removed {len(w['removed'])} item(s) that brought in numbers not in the results"
                      if w["removed"] else "") + "</p>")

    out.append("<h2>The idea</h2><dl>")
    for label, key in (("Problem", "problem"), ("How it's done now", "current_process"),
                       ("AI approach", "approach"), ("Submitted by", "submitter")):
        out.append(f"<dt>{label}</dt><dd>{esc(p[key]) or '<span class=muted>-</span>'}</dd>")
    out.append("</dl>")

    if card["metrics"]:
        out.append("<h2>Before and after <small>this round's pilot numbers against the locked baseline</small></h2>"
                   "<table><tr><th>Metric</th><th>Kind</th><th>Better when</th><th class=n>Baseline</th>"
                   "<th class=n>Pilot</th><th class=n>Change</th></tr>")
        for m in card["metrics"]:
            b, pi = m["baseline"], m["pilot"]
            out.append(f"<tr><td><b>{esc(m['name'])}</b> <span class=muted>({esc(m['unit'])})</span>"
                       f"{_bars(m) if m['kind'] == 'primary' else ''}</td><td>{esc(m['kind'])}</td>"
                       f"<td>{esc(m['direction'])}</td>"
                       f"<td class=n>{esc(num(b['mean']))}<br><span class='muted small'>n={b['n']}</span></td>"
                       f"<td class=n>{esc(num(pi['mean']))}<br><span class='muted small'>n={pi['n']}</span></td>"
                       f"<td class=n>{_change(m)}</td></tr>")
        out.append("</table>")
        out.append(_round_history(conn, card))

        hours_note = "" if card["hours_saved_per_year"] is not None else \
            '<p class="muted small">No hours or dollar value: the primary metric isn\'t a time unit, or volume isn\'t set.</p>'
        out.append("<h2>Value <small>first year</small></h2><div class=grid>"
                   f"<div class=tile><div class=v>{esc(num(card['hours_saved_per_year']))}</div><div class=k>hours saved per year</div></div>"
                   f"<div class=tile><div class=v>{esc(money(card['value_per_year']))}</div><div class=k>value per year</div></div>"
                   f"<div class=tile><div class=v>{esc(money(card['cost_one_time']))}</div><div class=k>one-time cost</div></div>"
                   f"<div class=tile><div class=v>{esc(money(card['cost_per_year']))}</div><div class=k>cost per year</div></div>"
                   f"<div class=tile><div class=v>{esc(pct(card['roi']))}</div><div class=k>first-year ROI</div></div>"
                   f"<div class=tile><div class=v>{esc('n/a' if card['payback_months'] is None else num(card['payback_months']))}</div>"
                   "<div class=k>months to pay back</div></div></div>" + hours_note +
                   f"<p class=\"muted small\">At {esc(money(s['hourly_rate']))} per hour and {esc(num(s['working_weeks']))} "
                   "working weeks. Hours in costs (build, training) are priced at the same rate.</p>")

    decisions = db.decisions(conn, pilot_id)
    if decisions:
        out.append("<h2>Decisions</h2><table><tr><th>Gate</th><th>Round</th><th>Decision</th>"
                   "<th>Rules said</th><th>By</th><th>Reason</th></tr>")
        for d in decisions:
            rules_said = esc(d["recommendation"] or "-")
            if d["overruled"]:
                rules_said += ' <span class="pill warn">overruled</span>'
            out.append(f"<tr><td class=nw>{'Gate 1' if d['gate'] == 'gate1' else 'Gate 2'}</td><td>{d['round']}</td>"
                       f"<td><b>{esc(d['decision'])}</b></td><td class=nw>{rules_said}</td><td>{esc(d['decided_by'])}</td>"
                       f"<td>{esc(d['reason'] or '')}</td></tr>")
        out.append("</table>")

    if p["status"] in ("scaled", "handed_off"):
        h = db.handoff(conn, pilot_id) or {}
        missing = lc.missing_handoff(conn, pilot_id)
        items = [("Owner", "owner"), ("Support contact", "support_contact"), ("User guide", "user_guide"),
                 ("Security brief", "security_brief"), ("Training done", "training_done")]
        out.append("<h2>Handoff checklist " + ('<small>complete</small>' if not missing else
                                               f'<small>{len(missing)} still to do</small>') + "</h2><ul class=check>")
        for label, key in items:
            value = h.get(key)
            detail = f": {esc(value)}" if key in ("owner", "support_contact") and value else ""
            out.append(f"<li class=\"{'yes' if value else 'no'}\">{label}{detail}</li>")
        out.append("</ul>")

    out.append("<h2>History</h2><table><tr><th>When (UTC)</th><th>Step</th><th>By</th><th>Note</th></tr>")
    for e in db.events(conn, pilot_id):
        step = esc(STATUS_WORDS.get(e["to_status"], e["to_status"]))
        if e["from_status"]:
            step = f"{esc(STATUS_WORDS.get(e['from_status'], e['from_status']))} → {step}"
        out.append(f"<tr><td class='small nw'>{esc(e['at'].replace('T', ' ').replace('+00:00', ''))}</td><td>{step}</td>"
                   f"<td>{esc(e['actor'] or '')}</td><td>{esc(e['reason'] or '')}</td></tr>")
    out.append("</table>")

    out.append(f"<footer>Thresholds used: at least {esc(num(s['min_samples']))} samples per phase, "
               f"{esc(pct(s['improvement_target']))} improvement target, guardrails may get worse by at most "
               f"{esc(pct(s['guardrail_limit']))}. The math and the recommendation come from fixed rules in code, "
               f"not AI. Generated {esc(db.now().replace('T', ' ').replace('+00:00', ' UTC'))}.</footer>")
    return _page(f"{p['title']} · AI pilot report", "\n".join(out), nonce)


PIPELINE = ("idea", "submitted", "needs_info", "approved", "baseline_set", "pilot_running", "results_in",
            "scaled", "handed_off", "stopped", "rejected")


def render_portfolio(conn, links=True):
    pf = scorecard.portfolio(conn)
    nonce = secrets.token_urlsafe(16)
    s = db.get_settings(conn)
    out = ["<header><p class=\"muted small\">AI pilot portfolio</p><h1>Where every AI idea stands</h1>",
           f"<p class=muted>{len(pf['pilots'])} pilots · Gate 2 decisions: {pf['gate2_decisions']} · "
           f"overruled: {pf['overrules']}</p></header>",
           "<div class=grid>"
           f"<div class=tile><div class=v>{esc(num(pf['hours_saved_by_scaled']))}</div><div class=k>hours saved per year by scaled pilots</div></div>"
           f"<div class=tile><div class=v>{esc(money(pf['value_by_scaled']))}</div><div class=k>value per year by scaled pilots</div></div>"
           f"<div class=tile><div class=v>{sum(len(pf['by_status'].get(x, [])) for x in ('scaled', 'handed_off'))}</div><div class=k>scaled or handed off</div></div>"
           f"<div class=tile><div class=v>{len(pf['by_status'].get('stopped', []))}</div><div class=k>stopped, with lessons</div></div>"
           "</div>",
           "<h2>By stage</h2><div class=stage>"]
    for st in PIPELINE:
        n = len(pf["by_status"].get(st, []))
        if n:
            out.append(f"<div><b class=\"{STATUS_TONE.get(st, '')}\">{n}</b><span>{esc(STATUS_WORDS[st])}</span></div>")
    out.append("</div>")

    out.append("<h2>All pilots</h2><table><tr><th>#</th><th>Pilot</th><th>Team</th><th>Stage</th><th class=n>Round</th>"
               "<th class=n>Primary change</th><th class=n>Hours / year</th><th>Rules say</th></tr>")
    order = {st: i for i, st in enumerate(PIPELINE)}
    for p in sorted(pf["pilots"], key=lambda p: (order.get(p["status"], 99), p["id"])):
        c = pf["cards"][p["id"]]
        prim = c["primary"]
        has_data = prim is not None and prim["pilot"]["n"] > 0
        change = _change(prim) if has_data else '<span class="muted">-</span>'
        hours = esc(num(c["hours_saved_per_year"])) if has_data else '<span class="muted">-</span>'
        rec = '<span class="muted">-</span>'
        if p["status"] in ("pilot_running", "results_in") and prim is not None:
            word, tone = OUTCOME[c["recommendation"]["outcome"]]
            rec = f'<span class="{tone}">{esc(word)}</span>'
        title = esc(p["title"])
        if links:
            title = f'<a href="pilot_{p["id"]}.html">{title}</a>'
        out.append(f"<tr><td>{p['id']}</td><td>{title}</td><td>{esc(p['team'] or '')}</td>"
                   f"<td>{_status_pill(p['status'])}</td><td class=n>{p['round']}</td><td class=n>{change}</td>"
                   f"<td class=n>{hours}</td><td>{rec}</td></tr>")
    out.append("</table>")

    gate2 = [d for d in db.decisions(conn) if d["gate"] == "gate2"]
    stops = [d for d in gate2 if d["decision"] == "stop"]
    if stops:
        out.append("<h2>Lessons from stopped pilots</h2>")
        for d in stops:
            out.append(f"<p><b>{esc(db.pilot(conn, d['pilot_id'])['title'])}</b></p>"
                       f"<p class=quote>{esc(d['reason'])}</p>")
    overruled = [d for d in gate2 if d["overruled"]]
    if overruled:
        out.append("<h2>Overruled recommendations</h2><table><tr><th>Pilot</th><th>Round</th><th>Rules said</th>"
                   "<th>Decided</th><th>Why</th></tr>")
        for d in overruled:
            out.append(f"<tr><td>{esc(db.pilot(conn, d['pilot_id'])['title'])}</td><td>{d['round']}</td>"
                       f"<td>{esc(d['recommendation'])}</td><td>{esc(d['decision'])}</td><td>{esc(d['reason'])}</td></tr>")
        out.append("</table>")
    rejected = [d for d in db.decisions(conn) if d["gate"] == "gate1" and d["decision"] == "reject"]
    if rejected:
        out.append("<h2>Rejected at Gate 1</h2>")
        for d in rejected:
            out.append(f"<p><b>{esc(db.pilot(conn, d['pilot_id'])['title'])}</b>: {esc(d['reason'])}</p>")

    out.append(f"<footer>Hours and value count only scaled and handed-off pilots, at {esc(money(s['hourly_rate']))} "
               f"per hour and {esc(num(s['working_weeks']))} working weeks. Recommendations come from fixed rules in code, "
               f"not AI. Generated {esc(db.now().replace('T', ' ').replace('+00:00', ' UTC'))}.</footer>")
    return _page("AI pilot portfolio", "\n".join(out), nonce)


def save_all(conn, directory=DEFAULT_DIR, pilot_ids=None):
    """Write pilot_<id>.html for each pilot (or the ones given) plus portfolio.html. Returns the paths."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    ids = pilot_ids or [r["id"] for r in conn.execute("SELECT id FROM pilots ORDER BY id")]
    paths = []
    for pid in ids:
        path = directory / f"pilot_{int(pid)}.html"
        path.write_text(render_pilot(conn, pid), encoding="utf-8")
        paths.append(path)
    if not pilot_ids:
        path = directory / "portfolio.html"
        path.write_text(render_portfolio(conn), encoding="utf-8")
        paths.append(path)
    return paths
