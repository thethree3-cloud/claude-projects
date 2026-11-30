"""How well does the scanner read a store display case? Full photo vs closer shots.

A shop case holds 50-60 cards per photo. This sends each photo whole, then cut
into 4 overlapping quarters (about 12-15 cards each, a stand-in for closer
shots), through the page's prompt, image shrinking and name matching (reused
from eval_scan.py). There's no answer key, so it reports what was read:
names matched exactly, corrected, unknown, and the names the quarters found
that the whole photo missed.

    python scanner_artifact/eval_store_case.py PHOTO [PHOTO ...]
Results: data/scanner_eval/store_case_<timestamp>.json
"""

import argparse
import json
import time
from datetime import datetime
from pathlib import Path

import anthropic
from dotenv import load_dotenv
from PIL import Image, ImageOps

import eval_scan as ev


def read(client, matcher, im):
    imgs = ev.images_for(im)
    content = [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": ev.b64(x)}} for x in imgs]
    content.append({"type": "text", "text": ev.page_prompt(len(imgs))})
    t0 = time.time()
    resp = client.beta.messages.create(model=ev.MODEL, max_tokens=16000, betas=["server-side-fallback-2026-07-01"],
                                       fallbacks="default", messages=[{"role": "user", "content": content}])
    text = "".join(b.text for b in resp.content if b.type == "text")
    m = __import__("re").search(r"\{.*\}", text, __import__("re").S)
    try:
        cards = json.loads(m.group(0))["cards"] if m else []
    except (json.JSONDecodeError, KeyError, TypeError):
        cards = []
    out = {"exact": [], "flavor": [], "corrected": [], "unknown": []}
    for c in cards:
        name, how = matcher.match(c.get("name", ""))
        out[how].append(name if name else c.get("name"))
        if how == "corrected":
            out[how][-1] = f"{c.get('name')} -> {name}"
    cost = resp.usage.input_tokens * ev.PRICE_IN + resp.usage.output_tokens * ev.PRICE_OUT
    return {"secs": round(time.time() - t0, 1), "cost": round(cost, 4), "images": len(imgs), **out}


def quarter_cuts(im):
    w, h = im.size
    cw, ch = round(w * 0.55), round(h * 0.55)
    return [im.crop((x, y, x + cw, y + ch)) for x, y in ((0, 0), (w - cw, 0), (0, h - ch), (w - cw, h - ch))]


def names(r):
    return set(r["exact"]) | set(r.get("flavor", [])) | {x.split(" -> ")[1] for x in r["corrected"]}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("photos", nargs="+")
    args = ap.parse_args(argv)
    load_dotenv(ev.ENV)
    client = anthropic.Anthropic()
    matcher = ev.Matcher([r[0] for r in json.loads(ev.CARDS.read_text(encoding="utf-8"))],
                         json.loads(ev.FLAVOR.read_text(encoding="utf-8")) if ev.FLAVOR.exists() else None)
    report, total = [], 0.0
    for path in args.photos:
        im = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
        whole = read(client, matcher, im)
        cuts = [read(client, matcher, c) for c in quarter_cuts(im)]
        total += whole["cost"] + sum(c["cost"] for c in cuts)
        cut_names = set().union(*(names(c) for c in cuts))
        row = {"photo": Path(path).name, "size": f"{im.size[0]}x{im.size[1]}", "whole": whole, "cuts": cuts,
               "whole_names": len(names(whole)), "cut_names": len(cut_names),
               "only_in_cuts": sorted(cut_names - names(whole)), "only_in_whole": sorted(names(whole) - cut_names)}
        report.append(row)
        print(f"{row['photo']} {row['size']}: whole photo {row['whole_names']} names "
              f"({len(whole['corrected'])} corrected, {len(whole['unknown'])} unknown, {whole['secs']}s); "
              f"4 closer cuts {row['cut_names']} names ({sum(len(c['corrected']) for c in cuts)} corrected, "
              f"{sum(len(c['unknown']) for c in cuts)} unknown)")
    print(f"total cost ${total:.2f}, model {ev.MODEL}")
    ev.OUT.mkdir(parents=True, exist_ok=True)
    out = ev.OUT / f"store_case_{datetime.now():%Y%m%d_%H%M%S}.json"
    out.write_text(json.dumps({"model": ev.MODEL, "cost": round(total, 2), "photos": report}, indent=1), encoding="utf-8")
    print(f"saved {out}")


if __name__ == "__main__":
    main()
