"""Command line for the AI Pilot Scorecard (Slice 1: no AI, no UI).

    python cli.py demo                          # fictional demo company in data/demo.db
    python cli.py --db data/demo.db list
    python cli.py --db data/demo.db show 1

Run `python cli.py -h` or `python cli.py <command> -h` for every option.
"""

import argparse
import sys

import db
import lifecycle as lc
import scorecard
from rules import num, pct

OUTCOME_WORDS = {"scale": "SCALE", "change": "CHANGE", "stop": "STOP", "measure_more": "MEASURE MORE"}


def money(x):
    return "n/a" if x is None else f"${x:,.0f}"


def change_text(m):
    """'40% better' / '12% worse' / 'held' for one metric row."""
    if m["kind"] == "primary":
        gain = m["improvement"]
        if gain is None:
            return "n/a"
        return f"{pct(gain)} better" if gain >= 0 else f"{pct(-gain)} worse"
    worse = m.get("worsening")
    if worse is None:
        return "n/a"
    return "held" if worse == 0 else f"{pct(worse)} worse"


def render(card):
    p, s, rec = card["pilot"], card["settings"], card["recommendation"]
    lines = [f"#{p['id']} {p['title']}  [{p['status']}, round {card['round']}]",
             f"Team: {p['team'] or '-'} · Tool: {p['tool'] or '-'} · Data: {p['data_sensitivity'] or '-'} · "
             f"Volume: {num(p['volume_per_week']) if p['volume_per_week'] is not None else '-'} per week"]
    if p["problem"]:
        lines.append(f"Problem: {p['problem']}")
    if card["metrics"]:
        lines.append("")
        lines.append(f"{'Metric':<44}{'Kind':<11}{'Baseline':>14}{'Pilot':>14}{'Change':>13}")
        for m in card["metrics"]:
            b, pi = m["baseline"], m["pilot"]
            label = f"{m['name']} ({m['unit']})"
            lines.append(f"{label[:43]:<44}{m['kind']:<11}{num(b['mean']) + ' n=' + str(b['n']):>14}"
                         f"{num(pi['mean']) + ' n=' + str(pi['n']):>14}{change_text(m):>13}")
    lines += ["",
              f"Hours saved per year: {num(card['hours_saved_per_year'])}   Value per year: {money(card['value_per_year'])}"
              f"   (at {money(s['hourly_rate'])}/hour, {num(s['working_weeks'])} weeks)",
              f"Costs: {money(card['cost_one_time'])} one-time + {money(card['cost_per_year'])} per year   "
              f"First-year ROI: {pct(card['roi'])}   Payback: "
              f"{'n/a' if card['payback_months'] is None else num(card['payback_months']) + ' months'}",
              "",
              f"Recommendation: {OUTCOME_WORDS[rec['outcome']]} ({rec['rule']})",
              f"  {rec['because']}",
              f"  Thresholds: {num(s['min_samples'])} samples per phase, {pct(s['improvement_target'])} improvement target, "
              f"guardrails may worsen by at most {pct(s['guardrail_limit'])}."]
    return "\n".join(lines)


SOURCE_WORDS = {"from_you": "you said", "suggested": "SUGGESTED, please confirm", "missing": "missing"}


def render_draft(result):
    d = result["draft"]
    lines = ["Draft submission (Claude's draft, checked by code; nothing is saved without --save):", ""]
    for name, f in d["fields"].items():
        value = f["value"] or "-"
        lines.append(f"  {name:<17}{value}")
        lines.append(f"  {'':<17}({SOURCE_WORDS[f['source']]})")
    if d["stated_numbers"]:
        lines += ["", "Numbers you gave:"]
        for n in d["stated_numbers"]:
            lines.append(f"  {n['what']:<17}{num(n['value'])} {n['unit']}   \"{n['quote']}\"")
    if d["suggested_metrics"]:
        lines += ["", "Suggested metrics (please confirm):"]
        for m in d["suggested_metrics"]:
            lines.append(f"  [{m['kind']}] {m['name']} ({m['unit']}, {m['direction']} is better)")
            if m["how_to_measure"]:
                lines.append(f"      how to measure: {m['how_to_measure']}")
    if d["questions"]:
        lines += ["", "Questions before this can go to Gate 1:"]
        lines += [f"  - {q}" for q in d["questions"]]
    if d["notes"]:
        lines += ["", f"Notes: {d['notes']}"]
    if result["removed"]:
        lines += ["", "Removed by the checker (Claude may not supply numbers or invalid values):"]
        lines += [f"  - {r}" for r in result["removed"]]
    info = result["info"]
    lines += ["", f"[{info['model']}, {info['input_tokens']} in / {info['output_tokens']} out tokens"
                  f"{', fallback model used' if info['fallback_used'] else ''}; log: {result['log']}]"]
    return "\n".join(lines)


def render_check(result):
    lines = ["Plan check", "", "Found by code:"]
    lines += [f"  [{i['severity'].upper()}] {i['message']}" for i in result["code"]] or ["  nothing"]
    if result.get("dry_run"):
        lines += ["", f"Dry run: Claude's request saved to {result['log']} (nothing sent)."]
        return "\n".join(lines)
    lines += ["", "Claude's review:"]
    lines += [f"  [{i['severity'].upper()}] ({i['topic']}) {i['message']}" for i in result["claude"]["issues"]] \
        or ["  no further issues"]
    if result["claude"]["summary"]:
        lines += ["", f"  {result['claude']['summary']}"]
    if result["removed"]:
        lines += ["", "Removed by the checker:"] + [f"  - {r}" for r in result["removed"]]
    info = result["info"]
    lines += ["", f"[{info['model']}, {info['input_tokens']} in / {info['output_tokens']} out tokens; log: {result['log']}]"]
    return "\n".join(lines)


def render_writeup(result):
    info = result["info"]
    tail = f"[{info['model']}, {info['input_tokens']} in / {info['output_tokens']} out tokens; log: {result['log']}]"
    if not result["accepted"]:
        lines = [f"Write-up REJECTED by the checker: {result['rejected']}. Nothing was saved."]
        lines += [f"  - {r}" for r in result["removed"]]
        return "\n".join(lines + ["", tail])
    w = result["content"]
    lines = ["Results write-up (Claude, checked by code; saved):", "", w["headline"], ""]
    for key, label in (("what_we_tried", "What we tried"), ("results", "Results"), ("guardrail", "Quality"),
                       ("decision", "Decision")):
        if w[key]:
            lines.append(f"{label}: {w[key]}")
    if w["next_steps"]:
        lines += ["", "Next steps:"] + [f"  - {x}" for x in w["next_steps"]]
    if result["removed"]:
        lines += ["", "Removed by the checker:"] + [f"  - {r}" for r in result["removed"]]
    return "\n".join(lines + ["", tail])


def render_list(conn):
    rows = [f"{'#':>3}  {'Status':<14}{'Rd':>3}  {'Recommendation':<15}Title"]
    for p in conn.execute("SELECT * FROM pilots ORDER BY id"):
        rec = scorecard.build(conn, p["id"])["recommendation"]["outcome"]
        shown = OUTCOME_WORDS[rec] if p["status"] in ("pilot_running", "results_in") else "-"
        rows.append(f"{p['id']:>3}  {p['status']:<14}{p['round']:>3}  {shown:<15}{p['title']}")
    return "\n".join(rows)


def render_portfolio(conn):
    pf = scorecard.portfolio(conn)
    lines = ["Pilots by stage:"]
    for status in lc.STATUSES:
        if status in pf["by_status"]:
            lines.append(f"  {status:<14}{len(pf['by_status'][status]):>3}  "
                         + ", ".join(p["title"] for p in pf["by_status"][status]))
    lines.append(f"Scaled or handed off: {num(pf['hours_saved_by_scaled'])} hours saved per year "
                 f"({money(pf['value_by_scaled'])}).")
    lines.append(f"Gate 2 decisions: {pf['gate2_decisions']}, overruled: {pf['overrules']}.")
    stops = [d for d in db.decisions(conn) if d["gate"] == "gate2" and d["decision"] == "stop"]
    for d in stops:
        lines.append(f"  Lesson from #{d['pilot_id']} {db.pilot(conn, d['pilot_id'])['title']}: {d['reason']}")
    return "\n".join(lines)


def build_parser():
    ap = argparse.ArgumentParser(description="AI Pilot Scorecard: intake to scale/change/stop, with the math in code.")
    ap.add_argument("--db", default=str(db.DEFAULT_PATH), help="database file (default: data/scorecard.db)")
    ap.add_argument("--by", default=None, help="your name, recorded in the event log")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list", help="every pilot with its status")
    sub.add_parser("portfolio", help="pilots by stage, hours saved, overrules, lessons")
    sp = sub.add_parser("show", help="one pilot's scorecard")
    sp.add_argument("pilot", type=int)
    sp = sub.add_parser("history", help="one pilot's event log and decisions")
    sp.add_argument("pilot", type=int)

    sp = sub.add_parser("add", help="add an idea")
    sp.add_argument("--title", required=True)
    for f in ("team", "submitter", "problem", "current-process", "approach", "tool"):
        sp.add_argument(f"--{f}")
    sp.add_argument("--data-sensitivity", choices=lc.SENSITIVITY)
    sp.add_argument("--volume-per-week", type=float, help="how often the task happens")

    sp = sub.add_parser("edit", help="change intake fields (before approval) or volume (before the baseline)")
    sp.add_argument("pilot", type=int)
    for f in ("title", "team", "submitter", "problem", "current-process", "approach", "tool"):
        sp.add_argument(f"--{f}")
    sp.add_argument("--data-sensitivity", choices=lc.SENSITIVITY)
    sp.add_argument("--volume-per-week", type=float)

    sp = sub.add_parser("submit", help="send an idea to Gate 1")
    sp.add_argument("pilot", type=int)
    sp = sub.add_parser("gate1", help="approve, reject, or ask for more info")
    sp.add_argument("pilot", type=int)
    sp.add_argument("decision", choices=("approve", "reject", "needs_info"))
    sp.add_argument("--reason")

    sp = sub.add_parser("metric", help="add a metric (before the baseline is set)")
    sp.add_argument("pilot", type=int)
    sp.add_argument("--name", required=True)
    sp.add_argument("--unit", required=True, help="minutes, hours, days, count, percent...")
    sp.add_argument("--kind", required=True, choices=("primary", "guardrail"))
    sp.add_argument("--direction", required=True, choices=("lower", "higher"), help="which way is better")

    sp = sub.add_parser("measure", help="add one measurement")
    sp.add_argument("pilot", type=int)
    sp.add_argument("--metric", required=True)
    sp.add_argument("--phase", required=True, choices=("baseline", "pilot"))
    sp.add_argument("--value", required=True)
    sp.add_argument("--on", dest="measured_on")
    sp.add_argument("--source")
    sp.add_argument("--note")

    sp = sub.add_parser("import", help="add measurements from a CSV (metric, phase, value[, measured_on, source, note])")
    sp.add_argument("pilot", type=int)
    sp.add_argument("csv")

    sp = sub.add_parser("cost", help="add a cost")
    sp.add_argument("pilot", type=int)
    sp.add_argument("--category", required=True, choices=("license", "api", "build", "training", "other"))
    sp.add_argument("--amount", required=True, type=float)
    sp.add_argument("--unit", required=True, choices=("usd", "hours"))
    sp.add_argument("--recurrence", required=True, choices=("one_time", "per_year"))
    sp.add_argument("--note")

    for name, text in (("baseline", "lock the baseline"), ("start", "start the pilot"),
                       ("results", "close the round so it can go to Gate 2"), ("handoff-done", "mark handed off")):
        sub.add_parser(name, help=text).add_argument("pilot", type=int)

    sp = sub.add_parser("gate2", help="decide scale / change / stop / measure_more (shows the recommendation)")
    sp.add_argument("pilot", type=int)
    sp.add_argument("decision", choices=lc.GATE2_DECISIONS)
    sp.add_argument("--reason")

    sp = sub.add_parser("handoff", help="fill in the handoff checklist")
    sp.add_argument("pilot", type=int)
    sp.add_argument("--owner")
    sp.add_argument("--support-contact")
    for f in ("user-guide", "security-brief", "training-done"):
        sp.add_argument(f"--{f}", action="store_true")

    sp = sub.add_parser("coach", help="Claude drafts a submission from your own words (asks before saving)")
    src = sp.add_mutually_exclusive_group(required=True)
    src.add_argument("--text", help="describe the slow or error-prone task in your own words")
    src.add_argument("--file", help="a text file with the description")
    sp.add_argument("--save", action="store_true", help="create the pilot from the draft (status: idea)")
    sp.add_argument("--accept-suggestions", action="store_true",
                    help="with --save: also save Claude's suggested fields and metrics")
    sp.add_argument("--dry-run", action="store_true", help="save the request to data/llm_input/ without sending it")

    sp = sub.add_parser("check", help="plan check before Gate 1: code checks, then Claude's review")
    sp.add_argument("pilot", type=int)
    sp.add_argument("--dry-run", action="store_true", help="code checks only; save Claude's request without sending")

    sp = sub.add_parser("writeup", help="Claude writes a results summary for leaders (checked by code, saved)")
    sp.add_argument("pilot", type=int)
    sp.add_argument("--dry-run", action="store_true", help="save the request to data/llm_input/ without sending")

    sp = sub.add_parser("handoff-doc", help="the handoff one-pager for a scaled pilot (Markdown, code only)")
    sp.add_argument("pilot", type=int)
    sp.add_argument("--out", help="write to this file instead of printing")

    sp = sub.add_parser("report", help="write HTML pages: every pilot plus the portfolio, or just the pilots given")
    sp.add_argument("pilots", type=int, nargs="*")
    sp.add_argument("--out", default=None, help="folder (default: data/reports)")

    sp = sub.add_parser("settings", help="show settings, or change one with --set key=value")
    sp.add_argument("--set", dest="assign")

    sp = sub.add_parser("demo", help="build the fictional demo database")
    sp.add_argument("--out", default=str(db.DEFAULT_PATH.parent / "demo.db"))
    return ap


def _fields(args, names):
    return {n.replace("-", "_"): getattr(args, n.replace("-", "_")) for n in names
            if getattr(args, n.replace("-", "_")) is not None}


def run(argv, out=sys.stdout):
    args = build_parser().parse_args(argv)
    if args.cmd == "demo":
        import demo
        path = demo.build(args.out)
        print(f"Demo database written to {path}\n", file=out)
        conn = db.connect(path)
        print(render_list(conn), file=out)
        return 0

    conn = db.connect(args.db)
    by = args.by
    c = args.cmd
    if c == "list":
        print(render_list(conn), file=out)
    elif c == "portfolio":
        print(render_portfolio(conn), file=out)
    elif c == "show":
        print(render(scorecard.build(conn, args.pilot)), file=out)
    elif c == "history":
        for e in db.events(conn, args.pilot):
            print(f"{e['at']}  {e['from_status'] or '-':>13} -> {e['to_status']:<14}{e['actor'] or ''}"
                  f"{'  · ' + e['reason'] if e['reason'] else ''}", file=out)
        for d in db.decisions(conn, args.pilot):
            extra = f" (rules said {d['recommendation']}{', OVERRULED' if d['overruled'] else ''})" if d["recommendation"] else ""
            print(f"{d['gate']} round {d['round']}: {d['decision']}{extra} by {d['decided_by']}"
                  f"{' · ' + d['reason'] if d['reason'] else ''}", file=out)
    elif c == "add":
        fields = _fields(args, ("team", "submitter", "problem", "current-process", "approach", "tool",
                                "data-sensitivity", "volume-per-week"))
        print(f"Added pilot #{lc.add_pilot(conn, args.title, actor=by, **fields)}", file=out)
    elif c == "edit":
        lc.update_pilot(conn, args.pilot, **_fields(args, ("title", "team", "submitter", "problem", "current-process",
                                                           "approach", "tool", "data-sensitivity", "volume-per-week")))
        print("Updated.", file=out)
    elif c == "submit":
        lc.submit(conn, args.pilot, by)
        print("Submitted to Gate 1.", file=out)
    elif c == "gate1":
        lc.gate1(conn, args.pilot, args.decision, by or "unknown", args.reason)
        print(f"Gate 1: {args.decision}.", file=out)
    elif c == "metric":
        lc.add_metric(conn, args.pilot, args.name, args.unit, args.kind, args.direction)
        print(f"Added {args.kind} metric '{args.name}'.", file=out)
    elif c == "measure":
        lc.add_measurement(conn, args.pilot, args.metric, args.phase, args.value,
                           measured_on=args.measured_on, source=args.source, note=args.note)
        print("Recorded.", file=out)
    elif c == "import":
        print(f"Imported {lc.import_csv(conn, args.pilot, args.csv)} measurement(s).", file=out)
    elif c == "cost":
        lc.add_cost(conn, args.pilot, args.category, args.amount, args.unit, args.recurrence, args.note)
        print("Cost added.", file=out)
    elif c == "baseline":
        lc.set_baseline(conn, args.pilot, by)
        print("Baseline locked. Next: start.", file=out)
    elif c == "start":
        lc.start(conn, args.pilot, by)
        print("Pilot running.", file=out)
    elif c == "results":
        lc.results_in(conn, args.pilot, by)
        print(render(scorecard.build(conn, args.pilot)), file=out)
    elif c == "gate2":
        rec, overruled = lc.gate2(conn, args.pilot, args.decision, by or "unknown", args.reason)
        print(f"Gate 2: {args.decision}. Rules recommended {rec['outcome']}"
              f"{' (overruled)' if overruled else ''}.", file=out)
    elif c == "handoff":
        items = _fields(args, ("owner", "support-contact"))
        items.update({k.replace("-", "_"): True for k in ("user-guide", "security-brief", "training-done")
                      if getattr(args, k.replace("-", "_"))})
        lc.update_handoff(conn, args.pilot, **items)
        missing = lc.missing_handoff(conn, args.pilot)
        print("Checklist complete. Next: handoff-done." if not missing else f"Still to do: {', '.join(missing)}", file=out)
    elif c == "handoff-done":
        lc.hand_off(conn, args.pilot, by)
        print("Handed off.", file=out)
    elif c == "coach":
        import coach
        text = args.text if args.text is not None else open(args.file, encoding="utf-8").read()
        result = coach.coach_intake(text, dry_run=args.dry_run)
        if result.get("dry_run"):
            print(f"Dry run: request saved to {result['log']} (nothing sent).", file=out)
            return 0
        print(render_draft(result), file=out)
        if args.save:
            pid, skipped = coach.save_draft(conn, result["draft"], args.accept_suggestions, actor=by)
            print(f"\nSaved as pilot #{pid} (status: idea).", file=out)
            if skipped:
                print(f"Not saved (Claude's suggestions; add --accept-suggestions to keep them): "
                      f"{', '.join(skipped)}", file=out)
    elif c == "check":
        import coach
        result = coach.check_plan(conn, args.pilot, dry_run=args.dry_run)
        print(render_check(result), file=out)
    elif c == "writeup":
        import writeup
        result = writeup.write_up(conn, args.pilot, dry_run=args.dry_run)
        if result.get("dry_run"):
            print(f"Dry run: request saved to {result['log']} (nothing sent).", file=out)
        else:
            print(render_writeup(result), file=out)
    elif c == "handoff-doc":
        import handoff
        text = handoff.render(conn, args.pilot)
        if args.out:
            with open(args.out, "w", encoding="utf-8") as f:
                f.write(text)
            print(f"Wrote {args.out}", file=out)
        else:
            print(text, file=out)
    elif c == "report":
        import report
        paths = report.save_all(conn, args.out or report.DEFAULT_DIR, args.pilots or None)
        for path in paths:
            print(path, file=out)
    elif c == "settings":
        if args.assign:
            key, _, value = args.assign.partition("=")
            db.set_setting(conn, key.strip(), value.strip())
        for k, v in db.get_settings(conn).items():
            print(f"{k:<20}{v}", file=out)
    return 0


def main(argv=None):
    try:
        return run(sys.argv[1:] if argv is None else argv)
    except Exception as e:  # noqa: BLE001 - every refusal below reads as "Not done: <why>"
        import coach
        if not isinstance(e, (lc.StepError, LookupError, ValueError, OSError, coach.CoachError)):
            raise
        print(f"Not done: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
