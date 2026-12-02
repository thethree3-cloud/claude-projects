"""Check Claude's answers before anyone sees them.

The rule this project is built on: **Claude never supplies a number.** How often
a task happens, how long it takes, what it costs: those come from a person.
So every number in Claude's output must already appear in what the person
wrote (or in the pilot's own record, for the plan check). A field, question or
note that brings in a new number is removed, and the removal is reported.

Numbers are compared as values, not text: "1,200", "1200" and "1200.0" match,
and number words ("six", "a dozen") count as numbers too, so a number can't
slip through spelled out.

Also checked here: enum values, the one-primary-metric rule, required fields
and lengths. Code adds a follow-up question for any required field Claude
left empty without asking about it.
"""

import re

# "zero", "one" and "half" are left out on purpose: "near zero", "the one that",
# "half the team" are ordinary words (the first live plan check lost its best
# point to "near zero"). Digits (0, 1, 0.5) are still caught.
WORDS = {w: i for i, w in enumerate(
    "_ _ two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
    "sixteen seventeen eighteen nineteen twenty".split()) if w != "_"}
WORDS.update({"thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
              "hundred": 100, "thousand": 1000, "dozen": 12, "twice": 2})
_NUM = re.compile(r"(?<![\w.])\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")
_WORD = re.compile(r"\b(" + "|".join(sorted(WORDS, key=len, reverse=True)) + r")\b", re.I)

REQUIRED_FIELDS = ("title", "team", "problem", "current_process", "data_sensitivity")
TEXT_FIELDS = ("title", "team", "problem", "current_process", "approach", "tool")
SENSITIVITY = ("public", "internal", "confidential", "restricted")
MAX_TEXT = 600
MAX_QUESTIONS = 6
MAX_METRICS = 4

QUESTION_FOR = {
    "title": "What should this pilot be called?",
    "team": "Which team does this work?",
    "problem": "What is the problem, in a sentence or two?",
    "current_process": "How is the work done today, step by step?",
    "data_sensitivity": "What kind of data would the AI see: public, internal, confidential or restricted?",
    "volume_per_week": "How many times a week does this task happen?",
}


def _value(token):
    return float(token.replace(",", ""))


# Counted as a number when a person writes it ("twice a day" allows a 2), but not when
# checking what Claude wrote: "entered twice" is ordinary language (the full eval run
# caught a good metric suggestion being removed for it).
ORDINARY_IN_OUTPUT = {"twice"}


def numbers_in(text, output=False):
    """Every number in a piece of text, as floats (digits and number words).
    output=True: checking Claude's text, where some number words are just words."""
    text = str(text or "")
    found = {_value(t) for t in _NUM.findall(text)}
    found |= {float(WORDS[w.lower()]) for w in _WORD.findall(text)
              if not (output and w.lower() in ORDINARY_IN_OUTPUT)}
    return found


def allowed_numbers(*sources):
    out = set()
    for s in sources:
        out |= numbers_in(s)
        if _ONE_UNIT.search(str(s or "")):
            out.add(1.0)              # "an hour" -> writing "1 hour" isn't inventing a number
    return out


# "an hour", "a week": the person gave the number 1 without writing it. Accepted only
# in a stated number's own quote, and only right before a time unit.
_ONE_UNIT = re.compile(r"\ban?\s+(minute|hour|day|week|month)s?\b", re.I)

_OTHER_PERIOD = re.compile(r"\b(day|days|daily|month|months|monthly|year|years|yearly|annual|annually)\b|\bper (shift|job)\b",
                           re.I)
_WEEK = re.compile(r"\bweek|\bweekly\b|\bsemana", re.I)

# Names, not quantities: the review steps are called "Gate 1" and "Gate 2".
_LABELS = re.compile(r"\bgate\s*[12]\b", re.I)


def _new_numbers(text, allowed):
    return sorted(n for n in numbers_in(_LABELS.sub("gate", str(text or "")), output=True) if n not in allowed)


def _fmt(n):
    return str(int(n)) if n == int(n) else str(n)


def _trim(text, limit):
    """Shorten at a word boundary with an ellipsis, never mid-word."""
    text = str(text or "").strip()
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def _norm(text):
    return re.sub(r"\s+", " ", str(text or "")).strip().lower()


def intake(answer, submission):
    """Clean the intake coach's draft. Returns (draft, removed): removed lists what was dropped and why."""
    allowed = allowed_numbers(submission)
    removed = []
    fields = {}
    raw_fields = answer.get("fields") or {}
    for name in TEXT_FIELDS + ("data_sensitivity",):
        f = raw_fields.get(name) or {}
        value = _trim(f.get("value"), MAX_TEXT)
        source = f.get("source") if f.get("source") in ("from_you", "suggested") else "missing"
        if not value:
            source = "missing"
        if name == "data_sensitivity" and value and value.lower() not in SENSITIVITY:
            removed.append(f"data_sensitivity {value!r} isn't one of {', '.join(SENSITIVITY)}")
            value, source = "", "missing"
        new = _new_numbers(value, allowed)
        if new:
            removed.append(f"{name}: brought in number(s) {', '.join(map(_fmt, new))} the person didn't give")
            value, source = "", "missing"
        fields[name] = {"value": value.lower() if name == "data_sensitivity" else value, "source": source}

    stated = []
    for s in answer.get("stated_numbers") or []:
        quote, value = str(s.get("quote") or ""), s.get("value")
        if s.get("what") not in ("volume_per_week", "time_per_task", "other"):
            removed.append(f"stated number with unknown kind {s.get('what')!r}")
            continue
        if not isinstance(value, (int, float)) or isinstance(value, bool) or value < 0:
            removed.append(f"stated number {value!r} isn't a usable number")
            continue
        if not quote or _norm(quote) not in _norm(submission):
            removed.append(f"stated number {_fmt(float(value))}: the quote isn't in what the person wrote")
            continue
        if float(value) not in numbers_in(quote) and not (float(value) == 1 and _ONE_UNIT.search(quote)):
            removed.append(f"stated number {_fmt(float(value))} doesn't appear in its quote {quote!r}")
            continue
        period = f"{s.get('unit') or ''} {quote}"
        if s["what"] == "volume_per_week" and _OTHER_PERIOD.search(period) and not _WEEK.search(period):
            # "120 a month" or "twice a day" is not a weekly count; converting it would be
            # inventing one. Found by the eval: the quote held the number, so it got through.
            removed.append(f"stated number {_fmt(float(value))}: called weekly volume, but it's per day/month/year "
                           f"({quote!r})")
            continue
        stated.append({"what": s["what"], "value": float(value), "unit": str(s.get("unit") or "")[:40], "quote": quote})

    metrics, primaries = [], 0
    for m in (answer.get("suggested_metrics") or [])[:MAX_METRICS]:
        if m.get("kind") not in ("primary", "guardrail") or m.get("direction") not in ("lower", "higher") \
                or not str(m.get("name") or "").strip() or not str(m.get("unit") or "").strip():
            removed.append(f"metric suggestion {m.get('name')!r}: incomplete or invalid kind/direction")
            continue
        text = " ".join(str(m.get(k) or "") for k in ("name", "unit", "how_to_measure"))
        new = _new_numbers(text, allowed)
        if new:
            removed.append(f"metric suggestion {m['name']!r}: brought in number(s) {', '.join(map(_fmt, new))}")
            continue
        if m["kind"] == "primary":
            primaries += 1
            if primaries > 1:
                removed.append(f"metric suggestion {m['name']!r}: a pilot has one primary metric")
                continue
        metrics.append({k: _trim(m.get(k), 500 if k == "how_to_measure" else 120)
                        for k in ("name", "unit", "kind", "direction", "how_to_measure")})

    questions = []
    for q in (answer.get("questions") or [])[:MAX_QUESTIONS]:
        q = _trim(q, 300)
        new = _new_numbers(q, allowed)
        if new:
            removed.append(f"question brought in number(s) {', '.join(map(_fmt, new))}: {q!r}")
            continue
        if q:
            questions.append(q)

    notes = _trim(answer.get("notes"), MAX_TEXT)
    new = _new_numbers(notes, allowed)
    if new:
        removed.append(f"notes brought in number(s) {', '.join(map(_fmt, new))}")
        notes = ""

    # Code, not Claude, makes sure every gap gets a question.
    asked = " ".join(questions).lower()
    hints = {"title": ("call", "name", "title"), "team": ("team",), "problem": ("problem",),
             "current_process": ("today", "now", "current"), "data_sensitivity": ("data", "sensitiv"),
             "volume_per_week": ("how often", "how many", "per week", "a week")}
    gaps = [f for f in REQUIRED_FIELDS if fields[f]["source"] == "missing"]
    if not any(s["what"] == "volume_per_week" for s in stated):
        gaps.append("volume_per_week")
    for gap in gaps:
        if not any(h in asked for h in hints[gap]):
            questions.append(QUESTION_FOR[gap])

    return {"fields": fields, "stated_numbers": stated, "suggested_metrics": metrics,
            "questions": questions, "notes": notes, "gaps": gaps}, removed


def plan_check(answer, pilot_record_text):
    """Clean the plan check. Numbers must come from the pilot's own record."""
    allowed = allowed_numbers(pilot_record_text)
    removed, issues = [], []
    for i in answer.get("issues") or []:
        if i.get("severity") not in ("blocker", "warning", "tip") or \
                i.get("topic") not in ("metric", "guardrail", "baseline", "data", "scope", "cost", "other"):
            removed.append(f"issue with an invalid severity or topic: {i.get('severity')!r}/{i.get('topic')!r}")
            continue
        message = _trim(i.get("message"), MAX_TEXT)
        new = _new_numbers(message, allowed)
        if new:
            removed.append(f"issue brought in number(s) {', '.join(map(_fmt, new))}: {message!r}")
            continue
        if message:
            issues.append({"severity": i["severity"], "topic": i["topic"], "message": message})
    summary = _trim(answer.get("summary"), MAX_TEXT)
    new = _new_numbers(summary, allowed)
    if new:
        removed.append(f"summary brought in number(s) {', '.join(map(_fmt, new))}")
        summary = ""
    order = {"blocker": 0, "warning": 1, "tip": 2}
    issues.sort(key=lambda i: order[i["severity"]])
    return {"issues": issues, "summary": summary}, removed


WRITEUP_TEXT = ("headline", "what_we_tried", "results", "guardrail", "decision")
OUTCOMES = ("scale", "change", "stop", "measure_more")


def writeup(answer, results_text, expected_outcome):
    """Check a results write-up. Returns (content or None, removed, rejected).

    Numbers must appear in the computed results (same values; "$120K" for "$120,560" is a
    new number). A field that brings in one is emptied; a next step is dropped. The whole
    write-up is rejected if it states a different outcome than the real one, or if no
    headline is left: a summary that misreports the decision is worse than none."""
    if not isinstance(answer, dict):
        return None, [], "no usable answer"
    allowed = allowed_numbers(results_text)
    removed = []
    if answer.get("outcome") not in OUTCOMES:
        return None, removed, f"outcome {answer.get('outcome')!r} isn't one of {', '.join(OUTCOMES)}"
    if answer["outcome"] != expected_outcome:
        return None, removed, f"says the outcome is {answer['outcome']!r}, but it is {expected_outcome!r}"
    content = {"outcome": answer["outcome"]}
    for field in WRITEUP_TEXT:
        text = _trim(answer.get(field), MAX_TEXT)
        new = _new_numbers(text, allowed)
        if new:
            removed.append(f"{field}: brought in number(s) {', '.join(map(_fmt, new))} not in the results")
            text = ""
        content[field] = text
    steps = []
    for step in (answer.get("next_steps") or [])[:4]:
        step = _trim(step, 300)
        new = _new_numbers(step, allowed)
        if new:
            removed.append(f"next step brought in number(s) {', '.join(map(_fmt, new))}: {step!r}")
        elif step:
            steps.append(step)
    content["next_steps"] = steps
    if not content["headline"]:
        return None, removed, "nothing usable left in the headline"
    return content, removed, None
