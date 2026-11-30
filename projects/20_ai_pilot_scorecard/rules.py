"""Decision rules: scale, change, stop, or measure more.

Code applies them, never AI. The thresholds are settings, and the rule that
fired is always returned in plain words with its numbers, so a reader can
check it without trusting the tool. A person makes the final call at Gate 2
and can overrule the recommendation with a reason.

Order (first match wins):
1. Not enough data: fewer than `min_samples` in either phase, for any metric.
2. Stop: the primary metric didn't improve at all.
3. A guardrail got worse past `guardrail_limit`:
   change on the first round; stop if a change round already ran.
4. The primary metric improved but by less than `improvement_target`:
   change on the first round; stop if a change round already ran.
5. Scale: the target was met and every guardrail held.
"""

SCALE, CHANGE, STOP, MEASURE_MORE = "scale", "change", "stop", "measure_more"

# Floating point makes 1.1 - 1 come out as 0.10000000000000009, which would put
# a guardrail that got worse by exactly the limit over it. Compare with a hair of
# tolerance so the thresholds mean what the settings say.
EPS = 1e-9


def pct(x):
    if x is None:
        return "n/a"
    if x == float("inf"):
        return "from zero"
    return f"{x * 100:,.0f}%"


def num(x):
    if x is None:
        return "n/a"
    return f"{x:,.0f}" if abs(x) >= 100 else f"{x:,.2f}".rstrip("0").rstrip(".")


def _result(outcome, rule, because):
    return {"outcome": outcome, "rule": rule, "because": because}


def _move(m):
    return (f"{m['name']} went from {num(m['baseline']['mean'])} to {num(m['pilot']['mean'])} {m['unit']} "
            f"({m['baseline']['n']} baseline / {m['pilot']['n']} pilot samples)")


def recommend(card, settings):
    primary, guards, round_ = card["primary"], card["guardrails"], card["round"]
    if primary is None or not guards:
        missing = "a primary metric" if primary is None else "a guardrail metric"
        return _result(MEASURE_MORE, "setup incomplete", f"The pilot needs {missing} before it can be judged.")

    need = settings["min_samples"]
    short = [f"{m['name']} ({m['baseline']['n']} baseline, {m['pilot']['n']} pilot)"
             for m in [primary, *guards] if m["baseline"]["n"] < need or m["pilot"]["n"] < need]
    if short:
        return _result(MEASURE_MORE, "not enough data",
                       f"Each metric needs at least {need} samples per phase. Short: {'; '.join(short)}.")

    gain, target = primary["improvement"], settings["improvement_target"]
    if gain is None:
        return _result(MEASURE_MORE, "can't compare",
                       f"{primary['name']} has a baseline of zero, so the change can't be measured as a percentage.")
    if gain <= EPS:
        return _result(STOP, "no improvement",
                       f"{_move(primary)}: no better than before ({pct(gain)}).")

    limit = settings["guardrail_limit"]
    broken = [g for g in guards if g["worsening"] is not None and g["worsening"] > limit + EPS]
    if broken:
        g = broken[0]
        what = f"{_move(g)}, {pct(g['worsening'])} worse; the limit is {pct(limit)}"
        if round_ > 1:
            return _result(STOP, "guardrail broken again", f"{what}. A change round already ran.")
        return _result(CHANGE, "guardrail broken",
                       f"{_move(primary)} ({pct(gain)} better), but {what}. Fix the cause and run another round.")

    if gain < target - EPS:
        what = f"{_move(primary)}: {pct(gain)} better; the target is {pct(target)}"
        if round_ > 1:
            return _result(STOP, "below target again", f"{what}. A change round already ran.")
        return _result(CHANGE, "below target", f"{what}. Adjust and run another round.")

    held = "; ".join(f"{g['name']} held ({num(g['baseline']['mean'])} to {num(g['pilot']['mean'])} {g['unit']})"
                     for g in guards)
    return _result(SCALE, "target met, guardrails held",
                   f"{_move(primary)}: {pct(gain)} better against a {pct(target)} target. {held}.")
