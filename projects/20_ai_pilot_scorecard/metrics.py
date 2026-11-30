"""The math. Pure functions over plain numbers: no database, no AI.

Every number on a scorecard comes from here, so every function is tested
against hand-worked examples in test_slice1.py.
"""

from statistics import mean

# Units the time-saved math understands, converted to hours. Anything else
# (counts, percentages, scores) can still be a metric, but gets no dollar value.
TIME_UNITS = {"minutes": 1 / 60, "minute": 1 / 60, "min": 1 / 60,
              "hours": 1.0, "hour": 1.0, "hr": 1.0, "hrs": 1.0,
              "days": None, "day": None}  # days use the hours_per_day setting


def summary(values):
    """{'n', 'mean'} for one phase; mean is None with no samples."""
    return {"n": len(values), "mean": mean(values) if values else None}


def improvement(baseline_mean, pilot_mean, direction):
    """Relative change in the good direction: 0.25 means 25% better, negative means worse.

    None when it can't be worked out (no data, or a baseline of zero)."""
    if baseline_mean is None or pilot_mean is None or baseline_mean == 0:
        return None
    change = (baseline_mean - pilot_mean) / abs(baseline_mean)
    return change if direction == "lower" else -change


def worsening(baseline_mean, pilot_mean, direction):
    """How much worse a guardrail got, as a fraction (0 if it held or improved).

    A baseline of zero that got worse at all is infinitely worse: 0 errors
    becoming 1 error is a breach whatever the limit."""
    if baseline_mean is None or pilot_mean is None:
        return None
    worse = pilot_mean - baseline_mean if direction == "lower" else baseline_mean - pilot_mean
    if worse <= 0:
        return 0.0
    if baseline_mean == 0:
        return float("inf")
    return worse / abs(baseline_mean)


def hours_per_unit(unit, hours_per_day):
    """Hours in one unit of a time metric, or None if the unit isn't time."""
    u = (unit or "").strip().lower()
    if u not in TIME_UNITS:
        return None
    return TIME_UNITS[u] if TIME_UNITS[u] is not None else float(hours_per_day)


def hours_saved_per_year(baseline_mean, pilot_mean, unit, volume_per_week, settings):
    """Hours saved in a year, or None when the metric isn't time or volume is unknown.

    Saved per task (baseline - pilot, in hours) x tasks per week x working weeks.
    Negative when the pilot is slower."""
    per_unit = hours_per_unit(unit, settings["hours_per_day"])
    if per_unit is None or volume_per_week is None or baseline_mean is None or pilot_mean is None:
        return None
    return (baseline_mean - pilot_mean) * per_unit * volume_per_week * settings["working_weeks"]


def cost_totals(costs, hourly_rate):
    """(one_time_usd, per_year_usd). Hours (build, training) are priced at the hourly rate."""
    one_time = per_year = 0.0
    for c in costs:
        usd = c["amount"] * (hourly_rate if c["unit"] == "hours" else 1)
        if c["recurrence"] == "one_time":
            one_time += usd
        else:
            per_year += usd
    return one_time, per_year


def roi(value_per_year, one_time, per_year):
    """First-year ROI: (value - cost) / cost. None without a value or without costs."""
    cost = one_time + per_year
    if value_per_year is None or cost == 0:
        return None
    return (value_per_year - cost) / cost


def payback_months(value_per_year, one_time, per_year):
    """Months until the one-time cost is paid back by the net monthly value.

    0 with no one-time cost; None when the net value is zero or negative (never pays back)."""
    if value_per_year is None:
        return None
    net_monthly = (value_per_year - per_year) / 12
    if net_monthly <= 0:
        return None
    return one_time / net_monthly
