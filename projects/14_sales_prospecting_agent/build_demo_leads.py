"""Build the public demo's lead file by running the real pipeline on the fictional data.

    python build_demo_leads.py --only "Keystone Precision Machining" "Quellmark Cold Storage"   # pilot
    python build_demo_leads.py                                                                 # all 25
    python build_demo_leads.py --merge --only NAME ...   # re-run some; keep the rest of demo_leads.csv

Everything it reads is fictional (generate_sample_data.py: Brightline Sensor Co., the
Fictional Plant Automation & Reliability Expo, 25 invented exhibitors). It writes
demo/demo_leads.csv (or demo/pilot_leads.csv with --only) and copies the fictional input
PDFs it read next to it, plus demo/BUILD.md recording
how the file was made, what it cost and the token counts from the API's own usage fields.

It makes paid Claude calls (the project's model, plus web search for exhibitors with no
profile page), so it's run by hand, never in CI. The demo app only reads its output.
"""

import argparse
import csv
import shutil
import sys
import time
from datetime import date
from pathlib import Path

from dotenv import load_dotenv

import generate_sample_data as sample
import web_search_agent
from extract_exhibitor_profiles import build_profile_lookup, extract_exhibitor_profiles
from extract_exhibitors import extract_company_names
from pipeline import evaluate_lead

HERE = Path(__file__).resolve().parent
DEMO_DIR = HERE / "demo"
FIELDNAMES = ["company_name", "score", "band", "fit_reason", "state", "country",
              "salesperson_name", "territory", "source"]
# $ per million tokens (input, output) and per web search, first-party API.
PRICES = {"claude-haiku-4-5-20251001": (1.00, 5.00)}
PER_SEARCH = 0.01


def load_key():
    """The repo's .env, found by walking up (web_search_agent's fixed path misses it in a worktree)."""
    for parent in HERE.parents:
        if (parent / ".env").is_file():
            load_dotenv(parent / ".env")
            return
    raise SystemExit("No .env with ANTHROPIC_API_KEY found above this folder.")


class UsageMeter:
    """Wraps the shared client so every messages.create call's usage is recorded."""

    def __init__(self, client):
        self.client, self.calls, self.input, self.output, self.searches = client, 0, 0, 0, 0
        real_create = client.messages.create

        def create(**kwargs):
            response = real_create(**kwargs)
            self.calls += 1
            self.input += response.usage.input_tokens or 0
            self.output += response.usage.output_tokens or 0
            stu = getattr(response.usage, "server_tool_use", None)
            self.searches += getattr(stu, "web_search_requests", 0) or 0
            return response

        client.messages.create = create

    def cost(self):
        pin, pout = PRICES[web_search_agent.MODEL]
        return (self.input * pin + self.output * pout) / 1e6 + self.searches * PER_SEARCH


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", nargs="+", help="exhibitor names to run (a pilot); default: all")
    ap.add_argument("--merge", action="store_true",
                    help="with --only: replace those rows in demo/demo_leads.csv, keep the others, "
                         "drop rows no longer in the fictional list, and log the run in BUILD.md")
    args = ap.parse_args(argv)

    load_key()
    for write in (sample.write_exhibitor_list_pdf, sample.write_exhibitor_profiles_pdf,
                  sample.write_sample_client_profile, sample.write_sample_territory_routing):
        write()
    data = sample.DATA_DIR
    names = extract_company_names(str(data / "sample_expo_exhibitors.pdf"))
    lookup = build_profile_lookup(extract_exhibitor_profiles(str(data / "sample_exhibitor_profiles.pdf")))
    if names != sample.EXHIBITORS:
        raise SystemExit("The exhibitor list read from the PDF doesn't match generate_sample_data.EXHIBITORS.")
    if args.only:
        unknown = set(args.only) - set(names)
        if unknown:
            raise SystemExit(f"Not in the fictional list: {', '.join(sorted(unknown))}")
        names = [n for n in names if n in args.only]

    meter = UsageMeter(web_search_agent.get_client())
    DEMO_DIR.mkdir(exist_ok=True)
    if args.merge and not args.only:
        raise SystemExit("--merge needs --only")
    out = DEMO_DIR / ("pilot_leads.csv" if args.only and not args.merge else "demo_leads.csv")
    started, failures, rows = time.time(), [], []
    for i, name in enumerate(names, 1):
        try:
            lead = evaluate_lead(name, str(data / "sample_client_profile.yaml"),
                                 str(data / "sample_territory_routing.csv"), exhibitor_profiles=lookup)
        except Exception as exc:  # noqa: BLE001 - record and keep going; a gap is reported, never hidden
            failures.append((name, repr(exc)))
            print(f"[{i}/{len(names)}] FAILED {name}: {exc}", file=sys.stderr)
            continue
        loc = lead.get("location") or {}
        # Sources point at the fictional PDF by file name only, never a local path.
        source = lead["source"].replace(str(data) + "/", "") if lead["source"] else lead["source"]
        rows.append({"company_name": lead["company_name"], "score": lead["score"], "band": lead["band"],
                     "fit_reason": lead["fit_reason"], "state": loc.get("state") or "",
                     "country": loc.get("country") or "", "salesperson_name": lead["salesperson_name"],
                     "territory": lead["territory"] or "", "source": source})
        print(f"[{i}/{len(names)}] {name} -> {lead['score']}/{lead['band']}, {lead['salesperson_name']}, "
              f"{'web search' if lead['source'] == 'Web search' else 'PDF profile'}")
    if args.merge:
        with out.open(newline="") as f:
            kept = {r["company_name"]: r for r in csv.DictReader(f)}
        kept.update({r["company_name"]: r for r in rows})
        rows_out = [kept[n] for n in sample.EXHIBITORS if n in kept]   # fictional list order; stale names dropped
    else:
        rows_out = rows
    with out.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
        writer.writeheader()
        writer.writerows(rows_out)
    if out.name == "demo_leads.csv":
        # The demo offers the input PDFs for download; ship the exact ones this run read,
        # so every "page N" source in the lead file points at the right page.
        for name in ("sample_expo_exhibitors.pdf", "sample_exhibitor_profiles.pdf"):
            shutil.copyfile(data / name, DEMO_DIR / name)

    elapsed = time.time() - started
    bands = {b: sum(r["band"] == b for r in rows) for b in ("High", "Medium", "Low", "Unknown")}
    summary = (f"{len(rows)} of {len(names)} exhibitors in {elapsed:.0f}s; {meter.calls} Claude calls, "
               f"{meter.input:,} in / {meter.output:,} out tokens, {meter.searches} web searches; "
               f"cost ${meter.cost():.3f} ({web_search_agent.MODEL}). Bands: {bands}. Failures: {len(failures)}.")
    print("\n" + summary)
    if args.merge:
        bands_all = {b: sum(r["band"] == b for r in rows_out) for b in ("High", "Medium", "Low", "Unknown")}
        with (DEMO_DIR / "BUILD.md").open("a", encoding="utf-8") as f:
            f.write(f"- {date.today().isoformat()}, re-ran {len(names)} exhibitors (`--merge`): {summary} "
                    f"File now: {len(rows_out)} leads, bands {bands_all}.\n")
    if not args.only:
        (DEMO_DIR / "BUILD.md").write_text(
            f"# How `demo_leads.csv` was made\n\n"
            f"Built {date.today().isoformat()} by `python build_demo_leads.py`: the **real pipeline**\n"
            f"(`pipeline.evaluate_lead`) on the **fictional** data from `generate_sample_data.py`.\n"
            f"Exhibitors with a profile page were scored from the PDF text, and the rest by web\n"
            f"search. Their invented names find nothing real, so they land in the Unknown band.\n\n"
            f"- {summary}\n"
            + ("".join(f"- Failed: {n}: {e}\n" for n, e in failures)) +
            f"\nThe demo app only reads this file; it makes no Claude or HubSpot calls.\n",
            encoding="utf-8")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
