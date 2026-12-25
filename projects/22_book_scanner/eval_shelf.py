"""Read shelf photos the way the page does (same prompt, same 5 images) and save the replies.

    python eval_shelf.py --out DIR PHOTO [PHOTO ...]      # about 3-8 cents a photo

The web app uses this same model. The artifact runs on whichever one the viewer's Claude plan serves.
"""
import argparse, re, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "18_commander_deck_builder" / "scanner_artifact"))
import eval_scan as base  # noqa: E402  image encoding and the key file
import anthropic  # noqa: E402
from dotenv import load_dotenv  # noqa: E402
from PIL import Image, ImageOps  # noqa: E402

MODEL, PRICE_IN, PRICE_OUT = "claude-sonnet-5-6", 2 / 1e6, 10 / 1e6
CROPS = [(0, 0), (0, 0), (.44, 0), (0, .44), (.44, .44)]


def shots(im):
    """The whole photo and four quarters, long side 1600, small ones enlarged up to 3 times, like the page."""
    out = []
    for n, (x, y) in enumerate(CROPS):
        f = .56 if n else 1
        c = im.crop((round(im.width * x), round(im.height * y), round(im.width * (x + f)), round(im.height * (y + f))))
        k = min(3, 1600 / max(c.size))
        out.append(c.resize((round(c.width * k), round(c.height * k)), Image.LANCZOS))
    return out


def prompt():
    return re.search(r"const SHELF_PROMPT = `(.*?)`;", (HERE / "index.html").read_text(encoding="utf-8"), re.S).group(1)


def read(client, path, out):
    im = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
    content = [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": base.b64(x)}} for x in shots(im)]
    t = time.time()
    with client.messages.stream(model=MODEL, max_tokens=32000, output_config={"effort": "medium"}, messages=[{"role": "user", "content": content + [{"type": "text", "text": prompt()}]}]) as s:
        r = s.get_final_message()
    text = "".join(b.text for b in r.content if b.type == "text")
    (out / f"{Path(path).stem}.txt").write_text(text, encoding="utf-8")
    cost = r.usage.input_tokens * PRICE_IN + r.usage.output_tokens * PRICE_OUT
    return f"{Path(path).stem}: {len(text.splitlines())} lines, {r.stop_reason}, {time.time() - t:.0f}s, ${cost:.3f}", cost


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("photos", nargs="+")
    a = ap.parse_args()
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    load_dotenv(base.ENV)
    client = anthropic.Anthropic()
    with ThreadPoolExecutor(3) as ex:
        res = list(ex.map(lambda p: read(client, p, out), a.photos))
    for line, _ in res:
        print(line)
    print(f"total ${sum(c for _, c in res):.2f}")
