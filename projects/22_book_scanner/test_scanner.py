"""Browser tests for the book scanner page, with a stand-in for Claude, the account store and downloads.

    LD_LIBRARY_PATH=<nss libs> python test_scanner.py [--shots DIR] [--reply FILE --photo FILE]

Barcode photos are generated, so they show the decoder works, not how real store photos behave.
"""
import argparse
import functools
import http.server
import io
import json
import re
import threading
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter
from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
L = "0001101 0011001 0010011 0111101 0100011 0110001 0101111 0111011 0110111 0001011".split()
PAR = "LLLLLL LLGLGG LLGGLG LLGGGL LGLLGG LGGLLG LGGGLL LGLGLG LGLGGL LGGLGL".split()

REPLY = """1|The Growth of Cities|Hanmer|S|33,48 Older school nonfiction, few copies
1|Zoo|James Patterson|S|
1|Zoo|James Patterson|S|
2|...of Willow Creek||U|
2|<img src=x onerror=window.pwned=1>|Bad & Co|S|50,60 Has <b>markup</b>
2|Swallows & Martins|Angela Turner|S|86.5,40 Specialist bird guide
END|7"""

MOCK = r"""
window.__docs = {}; window.__saved = []; window.__subs = []; window.__reply = %s; window.__cover = {title:'SWALLOWS AND MARTINS', author:'Turner', isbn:'0-531-10056-1'};
const snap = (p) => ({ id: p.split('/').pop(), exists: p in __docs, data: () => __docs[p], metadata: { fromCache: false } });
const colSnap = (c) => ({ docs: Object.keys(__docs).filter(p => p.startsWith(c + '/')).map(snap), metadata: { fromCache: false } });
const fire = () => __subs.forEach(f => f());
const doc = (p) => ({ set: async v => { if (window.__failWrites) throw { code: 'x' }; __docs[p] = JSON.parse(JSON.stringify(v)); fire(); }, delete: async () => { delete __docs[p]; fire(); }, onSnapshot: cb => { const f = () => cb(snap(p)); __subs.push(f); setTimeout(f, 20); } });
const sample = async (prompt, o) => {
  if (o.webSearch) { window.__priceCalls = (window.__priceCalls || 0) + 1; if (window.__priceFail) throw { code: 'upstream_error' }; await new Promise(r => setTimeout(r, 20));
    return { text: prompt.split('\n').filter(l => /^\d+\. /.test(l)).map(l => { const n = parseInt(l); return l.includes('Growth') ? n + '|$8.00|14.00|ASKING|https://example.com/a"b' : l.includes('Swallows') ? n + '|9.33|9.33|SOLD|javascript:alert(1)' : n + '|NONE|NONE|ASKING|'; }).join('\n') }; }
  window.__images = o.images.length; window.__asked = [o.model, o.effort]; if (window.__fail) throw { code: window.__fail };
  const half = __reply.slice(0, __reply.length >> 1); o.onText({ text: half, delta: half });
  if (window.__hang) await new Promise((_, no) => o.signal.addEventListener('abort', () => no({ code: 'cancelled', text: half })));
  await new Promise(r => setTimeout(r, 30)); return { text: __reply, truncated: false, ...(window.__otherModel ? {} : { modelApplied: o.model }) }; };
sample.limits = async () => ({ images: { maxCount: 10 }, webSearch: true }); sample.json = async () => __cover;
const mcp = { callTool: async (srv, tool, input) => {
  (window.__mcp ??= []).push([srv, tool, input]); await new Promise(r => setTimeout(r, 15));
  if (window.__mcpFail) { const e = __mcpFail; if (e.once) window.__mcpFail = null; throw e; }
  const say = p => ({ content: [{ type: 'text', text: JSON.stringify(p) }], payload: p });
  if (tool === 'value_isbn') return say(input.isbn === '0' ? { status: 'bad_isbn' } : window.__isbn || { status: 'no_offer', isbn: input.isbn, title: '', author: '', year: '' });
  if (tool === 'value_sold') return say(window.__sold);
  if (window.__limit) { window.__limit--; return say({ results: input.books.map((b, i) => i ? { status: 'error', message: 'Google Books limit reached. Try again later' } : { status: 'no_match' }) }); }
  if (window.__daily) return say({ results: input.books.map(() => (window.__daily === 'old' ? { status: 'error', message: 'Google Books limit reached. Try again later' } : { status: 'error', message: "Google's daily limit is reached", daily: true })) });
  return say({ results: input.books.map(b => { const o = (window.__offers || {})[b.title] || { status: 'no_match' }, isbn = o.isbn || o.best?.isbn; return isbn && b.offers === false ? { status: 'isbn', isbn } : isbn && window.__spent ? { status: 'limit', kept: window.__spent === 'kept', isbn } : o; }) }); } };
window.claude = { use: async n => ({ sample, mcp, db: { doc, collection: c => ({ doc: i => doc(c + '/' + i), onSnapshot: cb => { const f = () => cb(colSnap(c)); __subs.push(f); setTimeout(f, 20); } }) }, downloads: { save: async f => { __saved.push(f); } }, assets: { upload: async b => { if (window.__photoFail) throw { code: __photoFail }; const id = 'photo' + String((window.__photos ??= []).length).padStart(27, '0'); __photos.push([id, b.type, b.size]); return { id }; }, delete: async id => { (window.__gone ??= []).push(id); return { deleted: true }; } } })[n] || null };
"""


_b = io.BytesIO()
Image.new("RGB", (60, 80), (90, 90, 90)).save(_b, "JPEG")
TINY = _b.getvalue()


def ean(digits, module=6, height=260):
    par, bits = PAR[int(digits[0])], "101"
    for d, p in zip(digits[1:7], par):
        code = L[int(d)]
        bits += code if p == "L" else "".join("10"[int(c)] for c in code)[::-1]
    bits += "01010" + "".join("".join("10"[int(c)] for c in L[int(d)]) for d in digits[7:]) + "101"
    im = Image.new("L", ((len(bits) + 24) * module, height + 60), 255)
    g = ImageDraw.Draw(im)
    for i, b in enumerate(bits):
        if b == "1":
            g.rectangle([(i + 12) * module, 30, (i + 13) * module - 1, 30 + height], fill=20)
    return im


def cover(digits, module=6, angle=0, blur=0, gray=False):
    """A 12-megapixel 'back cover' with text-like clutter and a barcode at the lower right."""
    im = Image.new("RGB", (3024, 4032), (118, 84, 60))
    g = ImageDraw.Draw(im)
    g.rectangle([250, 200, 2800, 3850], fill=(225, 214, 190))
    for y in range(400, 2500, 70):
        g.line([400, y, 2400 - (y * 37) % 500, y], fill=(60, 50, 50), width=18)
    if digits:
        b = ean(digits, module).convert("RGB")
        im.paste(b, (2650 - b.width, 3650 - b.height))
    if angle:
        im = im.rotate(angle, expand=True, fillcolor=(118, 84, 60), resample=Image.BICUBIC)
    if blur:
        im = im.filter(ImageFilter.GaussianBlur(blur))
    if gray:
        im = im.point(lambda v: int(70 + v * 0.45))
    out = io.BytesIO()
    im.save(out, "JPEG", quality=85)
    return {"name": "c.jpg", "mimeType": "image/jpeg", "buffer": out.getvalue()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--shots")
    ap.add_argument("--reply")
    ap.add_argument("--photo")
    a = ap.parse_args()

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *_):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(HERE)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url, bad, errs = f"http://127.0.0.1:{srv.server_port}/index.html", [], []

    def check(name, ok, info=""):
        print(("ok    " if ok else "FAIL  ") + name + (f"  {info}" if info and not ok else ""))
        if not ok:
            bad.append(name)

    with sync_playwright() as p:
        b = p.chromium.launch()

        def page(ctx, mock=True, reply=REPLY):
            g = ctx.new_page()
            g.set_default_timeout(8000)
            g.on("pageerror", lambda e: errs.append(str(e)))
            if mock:
                g.add_init_script(MOCK % json.dumps(reply))
            g.route("**/_blob/*", lambda q: q.fulfill(status=404) if q.request.url.endswith("9") else q.fulfill(content_type="image/jpeg", body=TINY))
            g.goto(url)
            return g

        def tab(g, t):
            g.click(f'nav a[href="#{t}"]')
            g.wait_for_timeout(60)

        ctx = b.new_context(viewport={"width": 390, "height": 844})
        g = page(ctx)

        # logic
        js = g.evaluate
        check("ISBN-13 good / bad digit", js("[isbn13('978-0-531-10056-1'), isbn13('9780531100562')]") == ["9780531100561", None])
        check("ISBN-10 converts, X digit", js("[isbn13('0531100561'), isbn13('080442957X'), isbn13('0531100562')]") == ["9780531100561", "9780804429573", None])
        r = "{fee:15,ship:5.5,min:3,extra:3}"
        check("decisions", js(f"[[14,'',2],[9.5,6.25,2],['','',2],[5,1,2],['',6,2],[0,'',2]].map(([sold,offer,paid])=>judge({{sold,offer,paid}},{r}).w)")
              == ["List on eBay", "Trade in", "Check prices", "Leave it", "Trade in", "Leave it"])
        check("title matching", js("[alike('Swallows & Martins','SWALLOWS AND MARTINS: an identification guide'),alike('Zoo','Zoology for all')]") == [1, 0])
        check("CSV quoting and formulas", js("[cell('a,\"b\"'),cell('=1+1'),cell('-2.50')]") == ['"a,""b"""', "'=1+1", "-2.50"])
        check("batches of 300", js("chunk([...Array(650).keys()],300).map(x=>x.length)") == [300, 300, 50])
        t = js("parseShelf('1|Dean Koontz The City|Dean Koontz|S|\\n1|Mission to the Moon (U)||S|\\n1|(U)||U|\\n1|James Patterson|James Patterson|U|\\n1|Steve Jobs|Walter Isaacson|S|').books.map(b=>[b.t,b.a,b.u,b.n])")
        check("author and unsure mark taken out of titles", t == [["The City", "Dean Koontz", 0, 1], ["Mission to the Moon", "", 1, 2], ["James Patterson", "James Patterson", 1, 3], ["Steve Jobs", "Walter Isaacson", 0, 4]], t)
        check("odd lines skipped", js("parseShelf('Here you go:\\n1|A|B|S|\\nx|C|D|S|\\n1||e|S|\\n1|Cut').books.length") == 1)

        check("changes made to one copy apply to another", js("(()=>{const a={b:[{t:1,s:''},{t:2}],x:1,y:{z:1}},m={b:[{t:1,s:'got'},{t:2}],y:{z:1},n:[1]},o={b:[{t:1,s:''},{t:2,s:'skip'}],x:1,y:{z:5}};return applyTo(o,changes(a,m))})()")
              == {"b": [{"t": 1, "s": "got"}, {"t": 2, "s": "skip"}], "y": {"z": 5}, "n": [1]})
        check("no change, no edits", js("changes({a:[1,{b:2}]},{a:[1,{b:2}]}).length") == 0)
        check("marked as the test version", "test version" in g.inner_text("h1") and "Claude plan" in g.inner_text("#v-shelf"))

        # shelf scan
        photo = cover("", 6)
        check("empty state", g.is_visible("#shelfNone") and not g.is_visible("#shelfOne"))
        g.set_input_files("#shelfFile", [photo])
        g.wait_for_selector("#shelfOne:not([hidden])")
        check("5 images sent", js("__images") == 5)
        src = re.search(r"^async function shot\(.*?^}", (HERE / "index.html").read_text(encoding="utf-8"), re.S | re.M).group(0)
        size = "async ([w, h, up]) => { " + src + """ const c = new OffscreenCanvas(w, h); c.getContext('2d').fillRect(0, 0, w, h);
          const [b] = await shot(await c.convertToBlob(), [[0, 0, 1, 1]], 1600, .9, up), i = await createImageBitmap(b); return [i.width, i.height]; }"""
        check("small photos are enlarged, large ones shrunk", [g.evaluate(size, a) for a in ([600, 800, 3], [300, 400, 3], [3000, 4000, 3], [600, 800, 1])]
              == [[1200, 1600], [900, 1200], [1200, 1600], [600, 800]])
        check("counts", [g.inner_text(x) for x in ("#c-all", "#c-pull", "#c-fix")] == ["6", "3", "1"])
        check("markup shown as text", js("window.pwned") is None and "<b>markup</b>" in g.inner_text("#look"))
        g.wait_for_function("document.querySelector('#look').innerText.includes('No price found') && document.querySelector('#priceSt').hidden")
        look = g.inner_text("#look")
        check("prices: buy, leave, none", "Buy\n" in look and "eBay makes $4.40" in look and "Leave\n" in look and "eBay makes $0.43" in look and g.inner_text("#c-buy") == "1", look)
        check("best buy listed first", "Growth" in g.inner_text("#look li >> nth=0"))
        check("only https price links", g.locator("#look a").count() == 1)
        check("price needed", "$11.18" in g.inner_text("#need"), g.inner_text("#need"))
        g.fill("#r-cost", "5")
        check("store price changes the result", g.inner_text("#c-buy") == "0" and "$14.71" in g.inner_text("#need"))
        g.fill("#r-cost", "2")
        check("price parsing", js("parsePrices('1|$1,200.50|NONE|SOLD|http://x.com\\n2|abc|~5|ASKING|\\n9|1|1|SOLD|',2)") == {"0": {"v": 1200.5, "lo": 1200.5, "sold": 1, "url": ""}, "1": {"v": None, "lo": None, "sold": 0, "url": ""}})
        check("pins", g.locator(".pin").count() == 3)
        g.click("#fixBox summary")
        g.fill("#fix input", "The Ladies of Willow Creek")
        g.click("[data-ok]")
        check("title fixed", g.inner_text("#c-fix") == "0" and not g.is_visible("#fixBox"))
        g.click("#look [data-skip]")
        check("skip", g.inner_text("#c-pull") == "2")
        g.click("#toast button")
        check("skip undone", g.inner_text("#c-pull") == "3")
        g.click("#restBox summary")
        g.fill("#find", "willow")
        check("find a title", g.locator("#rest li").count() == 1)
        g.click("#rest [data-pull]")
        check("pull by hand", g.inner_text("#c-pull") == "4")
        js("window.__priceFail=1")
        g.click("#price")
        g.wait_for_selector("#priceSt.err")
        check("price failure is reported and can be retried", g.is_visible("#price"))
        js("window.__priceFail=0")
        g.click("#price")
        g.wait_for_function("document.querySelector('#price').hidden && document.querySelector('#priceSt').hidden")
        g.fill("#find", "")
        g.set_input_files("#shelfFile", [photo])
        g.wait_for_function("document.querySelectorAll('#which option').length===2")
        check("repeat picks not doubled", g.inner_text("#c-pull") == "0" and "already on your pull list" in g.text_content("#seen"), g.text_content("#seen"))
        js("window.__hang=1")
        g.set_input_files("#shelfFile", [photo, photo])
        g.wait_for_selector("#stop:visible")
        g.wait_for_function("document.querySelector('#scanSt').innerText.includes('read so far')")
        g.click("#stop")
        g.wait_for_function("document.querySelector('#scanSt').innerText.includes('Stopped')")
        check("stop keeps what was read", g.locator("#which option").count() == 3)
        js("window.__hang=0;window.__fail='rate_limited'")
        g.set_input_files("#shelfFile", [photo, photo])
        g.wait_for_selector("#scanSt.err")
        check("limit message", "at its limit" in g.inner_text("#scanSt"))
        js("window.__fail=''")
        for _ in range(2):
            g.click("#delShelf")
        check("delete shelves", g.locator("#which option").count() == 1)
        tab(g, "pull")
        check("pull list leaves out poor profit", g.locator("#pull li").count() == 3 and "Swallows" not in g.inner_text("#pull"), g.inner_text("#pull"))
        g.check("#pull input >> nth=0")
        check("tick", g.locator("#pull li.done").count() == 1)

        # barcodes
        tab(g, "barcode")
        I = "9780531100561"
        for name, c in {"plain": cover(I), "small": cover(I, 4), "tilted 8": cover(I, 6, 8), "sideways": cover(I, 6, 90), "upside down": cover(I, 6, 180),
                        "tilted 25": cover(I, 6, 25), "soft focus": cover(I, 6, 0, 2.5), "dim": cover(I, 6, 0, 0, True)}.items():
            js("document.querySelector('#b-isbn').textContent='';document.querySelector('#backSt').hidden=true")
            g.set_input_files("#backFile", [c])
            g.wait_for_function("document.querySelector('#b-isbn').textContent||document.querySelector('#backSt').className.includes('err')")
            check(f"barcode, {name}", g.inner_text("#b-isbn") == I, g.inner_text("#backSt"))
        g.set_input_files("#backFile", [cover("0071831003997")])
        g.wait_for_selector("#backSt.err")
        check("store barcode refused", "not an ISBN" in g.inner_text("#backSt"))
        g.click("#ask")
        g.wait_for_function("document.querySelector('#backSt').innerText.includes('compare it')")
        check("Claude reads ISBN-10, matches pull list", g.inner_text("#b-isbn") == I and g.input_value("#b-t") == "Swallows & Martins")
        js("__cover.isbn='9780531100562'")
        g.set_input_files("#backFile", [cover("")])
        g.wait_for_selector("#ask:visible")
        g.click("#ask")
        g.wait_for_function("document.querySelector('#backSt').innerText.includes('fails the ISBN check')")
        check("bad digit from Claude refused", True)
        g.fill("#isbnIn", "123")
        g.click("#typed button")
        check("typed bad ISBN refused", "not a valid ISBN" in g.inner_text("#backSt"))
        g.fill("#isbnIn", "0-531-10056-1")
        g.click("#typed button")
        check("typed ISBN-10", g.inner_text("#b-isbn") == I)
        g.select_option("#b-pick", label="The Growth of Cities")
        g.fill("#b-sold", "14")
        g.fill("#b-paid", "2")
        check("verdict", "List on eBay" in g.inner_text("#verdict") and "$4.40" in g.inner_text("#verdict"))
        check("sold link", I in g.get_attribute("#l-sold", "href") and "LH_Sold=1" in g.get_attribute("#l-sold", "href"))
        if a.shots:
            g.screenshot(path=f"{a.shots}/barcode.png")
        g.click("#add")
        g.click("#noIsbn")
        check("needs a title or ISBN", g.is_disabled("#add"))
        g.fill("#b-t", "=The Cookie Cookbook")
        g.click("#add")
        tab(g, "cart")
        check("cart", g.locator("#cart li").count() == 2 and "1 without an ISBN" in g.inner_text("#expNote"))
        g.click("[data-part]")
        g.click("#saveAll")
        g.wait_for_timeout(50)
        s = js("__saved.map(f=>f.data)")
        check("ISBN file", s[0] == I + "\r\n", s)
        check("full cart file", "The Growth of Cities" in s[1] and "'=The Cookie" in s[1] and "4.40" in s[1], s)
        g.click("[data-edit] >> nth=0")
        g.fill("#b-sold", "30")
        tab(g, "cart")
        check("edit updates cart", "$18.00" in g.inner_text("#cart"))
        g.click("[data-rm] >> nth=1")
        g.click("#toast button")
        check("remove undone", g.locator("#cart li").count() == 2)
        if a.shots:
            g.screenshot(path=f"{a.shots}/cart.png")

        # saving
        g.wait_for_timeout(800)
        d = js("__docs")
        check("account copy", sum(k.startswith("cart/") for k in d) == 2 and sum(k.startswith("shelves/") for k in d) == 1, list(d))
        g.click("#cart summary >> nth=0")
        check("cart shows its math", "eBay fees, 15%" in g.inner_text("#cart") and "-$4.50" in g.inner_text("#cart") and "eBay profit" in g.inner_text("#cart"), g.inner_text("#cart"))
        g.click("a[href='#profit'] >> nth=0")
        out = g.inner_text("#m-out")
        check("eBay and trade-in both show at first", "eBay profit" in out and "Trade-in profit" in out and "$3.00" in out, out)
        g.fill("#m-sold", "20")
        g.fill("#m-offer", "7")
        out = g.inner_text("#m-out")
        check("math, line by line", all(x in out for x in ("$20.00", "-$3.00", "-$5.50", "-$2.00", "$9.50", "$7.00", "$5.00", "Buy", "beats trade-in by $4.50")), out)
        g.fill("#m-sold", "16")
        colors = g.evaluate("()=>['ebay','trade','no'].map(k=>{const e=document.createElement('div');e.className='verdict '+k;document.body.append(e);const c=getComputedStyle(e).backgroundColor;e.remove();return c})")
        check("both kinds of buy are green, leave is red", colors == ["rgb(30, 113, 69)", "rgb(30, 113, 69)", "rgb(179, 38, 30)"], colors)
        check("close call goes to trade-in", "Buy" in g.inner_text("#m-out .verdict") and "doesn't beat it by $3.00" in g.inner_text("#m-out"), g.inner_text("#m-out"))
        g.fill("#m-sold", "8")
        g.fill("#m-offer", "")
        check("a loss is shown as one", "-$0.70" in g.inner_text("#m-out") and "Leave" in g.inner_text("#m-out"))
        check("missing trade-in is explained", "No trade-in offer yet" in g.inner_text("#m-out") and "at least $4.00" in g.inner_text("#m-out"), g.inner_text("#m-out"))
        g.fill("#p-cost", "4")
        check("cost change shows everywhere", "-$2.70" in g.inner_text("#m-out") and g.input_value("#r-cost") == "4" and "$4.00" in g.inner_text("#m-table") and "$13.53" in g.inner_text("#m-table"), g.inner_text("#m-table"))
        g.select_option("#m-pick", label="The Growth of Cities")
        check("math for a saved book", "$30.00" in g.inner_text("#m-out") and "$18.00" in g.inner_text("#m-out") and not g.is_visible("#m-own"), g.inner_text("#m-out"))
        if a.shots:
            g.screenshot(path=f"{a.shots}/profit.png", full_page=True)
        g.select_option("#m-pick", "")
        g.fill("#r-fee", "100")
        check("fees of 100% don't break it", "None" in g.inner_text("#m-table"))
        g.fill("#r-fee", "15")
        g.fill("#p-cost", "2")
        g.wait_for_timeout(700)
        js("window.__failWrites=1")
        g.fill("#r-fee", "20")
        g.wait_for_function("document.querySelector('#sync').innerText.includes('Not saved')")
        check("failed save is reported", True)
        check("kept in browser", js("JSON.parse(localStorage['book-scanner-v1']).rules.fee") == "20")
        g.close()
        g = page(ctx)   # same browser, empty account: a different account state wins except unsent edits
        g.wait_for_function("document.querySelector('#sync').innerText.includes('Saved to your account')")
        g.wait_for_timeout(700)
        check("unsent edit survives reload", g.evaluate("__docs['settings/main']?.fee") == "20" and g.input_value("#r-fee") == "20")
        g.close()

        # the daily book cart
        c5 = b.new_context(viewport={"width": 390, "height": 844})
        g = page(c5, reply="1|Early Childhood|Bredekamp|S|\n1|Zoo|Patterson|S|\n2|Lost Trails|Smith|S|40,40 Regional history\n4|Mystery||S|\nEND|2")
        js = g.evaluate
        js("""()=>{const d=new Date(Date.now()-864e5*2),y=[d.getFullYear(),d.getMonth()+1,d.getDate()].map(n=>String(n).padStart(2,'0')).join('-');
              __docs['shelves/old1']={at:Date.now()-864e5*2,day:y,side:'A',name:'Side A, old',books:[{r:1,n:1,t:'Lost Trails',a:'Smith',u:0,st:'pull',why:'x'}],unread:0,cut:0};__subs.forEach(f=>f());}""")
        ok = "{status:'ok',editions:1,checked:1,unsure:false,low:%s,best:{title:'%s',year:'2020',isbn:'%s',good:%s}}"
        js("window.__offers={'Early Childhood':" + ok % ("9", "Early Childhood", "9780138049546", "9") + ",'Zoo':" + ok % ("0.1", "Zoo", "9780878576135", "0.1") + ",'Lost Trails':{status:'no_offer',editions:1,checked:1,isbn:'9780531100561'}}")
        tab(g, "daily")
        check("daily: starts empty, old cart not shown", not g.is_visible("#dayOut") and g.locator("#dayPhotos li").count() == 0)
        g.set_input_files("[data-side=A]", [photo])
        g.wait_for_function("document.querySelector('#d-isbn').textContent==='3' && document.querySelector('#priceSt').hidden && document.querySelector('#offerSt').hidden")
        look = g.inner_text("#dayLook")
        check("daily: side and shelf are named", "Side A, shelf 1, book 1" in look and "Side A, shelf 2, book 1" in look, look)
        check("daily: yesterday's same title doesn't hide today's", "Lost Trails" in look, look)
        check("daily: counts and left out", g.inner_text("#d-all") == "4" and "1 book left out" in g.inner_text("#dayNote"), g.inner_text("#dayNote"))
        g.click("[data-daypart]")
        g.wait_for_timeout(50)
        f = js("__saved.at(-1)")
        check("daily: file is plain ISBNs, best first, dud last", f["data"] == "9780138049546\r\n9780531100561\r\n9780878576135\r\n" and f["filename"].startswith("bookscouter-"), f)
        g.set_input_files("[data-side=B]", [photo, photo])
        g.wait_for_function("document.querySelectorAll('#dayPhotos li').length===3 && document.querySelector('#scanSt').hidden && document.querySelector('#offerSt').hidden && document.querySelector('#priceSt').hidden")
        check("daily: repeats counted once in the file", g.inner_text("#d-all") == "12" and g.inner_text("#d-isbn") == "3" and "3 books left out" in g.inner_text("#dayNote"), g.inner_text("#dayNote"))
        g.click("#dayKey")
        g.wait_for_timeout(50)
        f = js("__saved.at(-1).data")
        check("daily: list has titles and places", "Side B, photo 2, row 1, book 1" in f and "likely edition" in f and "none found" in f, f)
        if a.shots:
            g.screenshot(path=f"{a.shots}/daily.png", full_page=True)
        tab(g, "barcode")
        g.fill("#isbnIn", "9780804429573")
        g.click("#typed button")
        g.select_option("#b-pick", label="Lost Trails")
        g.click("#add")
        tab(g, "daily")
        check("daily: a scanned barcode replaces the guess", "1 scanned from a barcode" in g.inner_text("#dayNote"), g.inner_text("#dayNote"))
        g.click("[data-daypart]")
        g.wait_for_timeout(50)
        check("daily: scanned ISBN goes first", js("__saved.at(-1).data").startswith("9780804429573"))
        tab(g, "profit")
        g.fill("#r-batch", "2")
        tab(g, "daily")
        check("daily: splits at the file limit", g.locator("[data-daypart]").count() == 2)
        g.click("[data-drop] >> nth=0")
        check("daily: delete a photo", g.locator("#dayPhotos li").count() == 2)
        g.click("#toast button")
        check("daily: undo delete", g.locator("#dayPhotos li").count() == 3)
        tab(g, "pull")
        check("pull list leaves out old carts", "old" not in g.inner_text("#pull"), g.inner_text("#pull"))
        g.close()

        # the same store shelf again on a later day
        ca = b.new_context(viewport={"width": 390, "height": 844})
        g = page(ca, reply="1|Dull Old Novel|Ann Smith|S|\n1|Good Textbook|Bredekamp|S|\n1|Left Behind Once|Sam Jones|S|40,40 Regional history\n2|Fre Trads Oils|Lee|U|\n2|Brand New Arrival|Kim|S|\n2|Never Checked Pick|Fox|S|60,60 Field guide\n2|Dull Old Novel|Someone Else|S|\nEND|0")
        g.evaluate("""()=>{const D=864e5,at=Date.now()-D*3,o=(g,i)=>({g,lo:.2,y:'2020',i,n:2,c:2});
          __docs['shelves/sun']={at,name:'Sunday',unread:0,cut:0,books:[{r:1,n:1,t:'Dull Old Novel',a:'Ann Smith',u:0,st:'',o:o(.3,'9780878576135')},{r:1,n:2,t:'Good Textbook',a:'Bredekamp',u:0,st:'',o:o(50,'9780138049546')},
            {r:1,n:3,t:'Left Behind Once',a:'Sam Jones',u:0,st:'skip',why:'x'},{r:1,n:4,t:'Free Trade Oil',was:'Fre Trads Oils',a:'Lee',u:0,st:'',o:{s:'no_match'}},{r:1,n:5,t:'Never Checked Pick',a:'Fox',u:0,st:'pull',why:'x'},{r:1,n:6,t:'Taken Home',a:'Q',u:0,st:'got',why:'x'}]};
          __subs.forEach(f=>f())}""")
        tab(g, "pull")
        check("again: Sunday's pull list, without books already taken", "Good Textbook" in g.inner_text("#pull") and "Never Checked Pick" in g.inner_text("#pull") and "Taken Home" not in g.inner_text("#pull"), g.inner_text("#pull"))
        tab(g, "shelf")
        g.set_input_files("#shelfFile", [photo])
        g.wait_for_function("document.querySelector('#c-all').textContent==='7' && document.querySelector('#offerSt').hidden")
        g.evaluate("document.querySelectorAll('details').forEach(d=>d.open=true)")
        sb, look, rest = g.inner_text("#seen"), g.inner_text("#look"), g.inner_text("#rest")
        check("again: repeats are tucked away", "3 of these 7 books were seen before" in g.inner_text("#missed") and all(t in sb for t in ("Dull Old Novel", "Left Behind Once", "Free Trade Oil")) and g.inner_text("#seenN") == "3", sb)
        check("again: a repeat still worth buying stays in view", "Good Textbook" in look and "up to $50.00" in look and "Never Checked Pick" in look and "Left Behind" not in look, look)
        check("again: new books and same-title books by others stay", "Brand New Arrival" in rest and "Someone Else" in rest and "Ann Smith" not in rest, rest)
        check("again: a title corrected before isn't asked about again", not g.is_visible("#fixBox"))
        tab(g, "pull")
        check("again: listed once, where it is now", g.inner_text("#pull").count("Good Textbook") == 1 and g.inner_text("#pull").count("Never Checked Pick") == 1 and "Sunday" not in g.inner_text("#pull"), g.inner_text("#pull"))
        sent = [x["title"] for m in g.evaluate("__mcp") if m[1] == "value_titles" for x in m[2]["books"]]
        check("again: known books cost no lookups, and a new plain one waits for a tap", sent == ["Never Checked Pick"], sent)
        tab(g, "shelf")
        g.click("#seen [data-pull] >> nth=0")
        check("again: a tucked book can still be pulled", "Dull Old Novel" in g.inner_text("#look") and g.inner_text("#seenN") == "2")
        g.wait_for_function("Object.keys(__docs).some(k=>k.startsWith('shelves/')&&k!=='shelves/sun')")
        old = g.evaluate("()=>{const k=Object.keys(__docs).find(k=>k.startsWith('shelves/')&&k!=='shelves/sun');return __docs[k].books.map(b=>b.od)}")
        check("again: prices keep their real age", old[1] == g.evaluate("__docs['shelves/sun'].at") and old[4] is None, old)
        if a.shots:
            g.evaluate("document.querySelector('#toast').hidden=true")
            g.screenshot(path=f"{a.shots}/again.png", full_page=True)
        g.close()

        # one book read twice, wherever it stands: real misreads from the shelf photos, and real look-alikes
        cb = b.new_context(viewport={"width": 390, "height": 844})
        g = page(cb)
        same = lambda a, au, c, cu: g.evaluate("([t,a,u,b])=>sameBook({t,a},{t:u,a:b})", [a, au, c, cu])
        yes = [("Kismet Connection", "Ananya Devarajan", "Kismat Connection", "Ananya Devarajan"), ("Your Best Nap Now", "Martha Bolton", "Your Best Map Now", "Martha Bolton"),
               ("...shing Through", "Susan Isaacs", "Shining Through", "Susan Isaacs"), ("...cing in the Light", "Stansf...", "...cing in the Light", "Stansfield"),
               ("Shoes in the Freezer, Beer in the Flower Bed", "Joan Wilen & Lydia Wilen", "Sides in the Freezer, Beer in the Flower Bed", "Joan Wilen, Lydia Wilen"), ("Teachings of Thomas S. Monson", "", "Teachings of Thomas S. Monso...", "")]
        no = [('Natural Cures "They" Don\'t Want You to Know About', "Kevin Trudeau", 'Debt Cures "They" Don\'t Want You to Know About', "Kevin Trudeau"), ("2003 Southern Living Annual Recipes", "", "2001 Southern Living Annual Recipes", ""),
              ("Girl Online: Going Solo", "Zoe Sugg", "Girl Online", "Zoe Sugg"), ("Dune Part One", "Herbert", "Dune Part Two", "Herbert"), ("Complete Craft: Crafty Gifts", "", "Complete Craft: Knitted Crafts", ""),
              ("Outliers", "", "Outliers", ""), ("Dull Old Novel", "Ann Smith", "Dull Old Novel", "Someone Else"), ("Cat", "Lee", "Car", "Lee")]
        wrong = [x for x in yes if not same(*x)] + [x for x in no if same(*x)]
        check("same book: misreads match, look-alikes don't", not wrong, wrong)
        g.close()

        # the same day: a book moved to another shelf
        cc = b.new_context(viewport={"width": 390, "height": 844})
        g = page(cc, reply="1|Kismet Connection|Devarajan|S|\n1|Good Textbook|Bredekamp|S|\n1|Plain Old Book|Ray|S|\nEND|0")
        g.evaluate("window.__offers={'Good Textbook':{status:'ok',editions:1,checked:1,unsure:false,low:50,best:{title:'Good Textbook',year:'2020',isbn:'9780138049546',good:50}}}")
        g.set_input_files("#shelfFile", [photo])
        g.wait_for_function("document.querySelector('#look').innerText.includes('makes $48.00') && document.querySelector('#offerSt').hidden")
        g.evaluate("window.__reply='1|Good Textbook|Bredekamp|S|\\n1|Kismat Connection|Devarajan|S|\\n1|Something New|Orr|S|\\nEND|0'")
        g.set_input_files("#shelfFile", [photo])
        g.wait_for_function("document.querySelectorAll('#which option').length===2 && document.querySelector('#offerSt').hidden")
        g.evaluate("document.querySelectorAll('details').forEach(d=>d.open=true)")
        sb = g.inner_text("#seen")
        check("same day: a moved book is recognized", "Kismat Connection" in sb and "earlier today, left it" in sb and "already on your pull list" in sb and "Something New" in g.inner_text("#rest"), sb + g.inner_text("#rest"))
        tab(g, "pull")
        check("same day: still listed once", g.inner_text("#pull").count("Good Textbook") == 1, g.inner_text("#pull"))
        g.close()

        # shelf photos and their numbers are still there after a reload
        c9 = b.new_context(viewport={"width": 390, "height": 844})
        g = page(c9)
        g.set_input_files("#shelfFile", [photo])
        g.wait_for_function("Object.entries(__docs).some(([k,v])=>k.startsWith('shelves/')&&v.img)")
        kind = g.evaluate("__photos[0]")
        check("photo: a smaller copy is saved", kind[1] == "image/jpeg" and 1000 < kind[2] < 900000, kind)
        docs = g.evaluate("__docs")
        g.close()
        c9.add_init_script("window.__keep=" + json.dumps(docs))
        g = page(c9)
        g.evaluate("()=>{Object.assign(__docs,__keep);__subs.forEach(f=>f())}")
        shows = "()=>{const i=document.querySelector('#photoImg');return i.offsetParent&&i.complete&&i.naturalWidth>0&&document.querySelectorAll('.pin').length===3}"
        g.wait_for_function(shows)
        check("photo: picture and numbers are back after a reload", g.get_attribute("#photoImg", "src").startswith("/_blob/photo") and not g.is_visible("#noPhoto"))
        g.evaluate("""()=>{window.dropWait=300;for(const [id,img,at] of [['noimg1',undefined,9e12],['badimg1','x'.repeat(20)+'9',8e12]])__docs['shelves/'+id]={at,name:id,img,unread:0,cut:0,books:[{r:1,n:1,t:'Kept Title',a:'',u:0,st:'pull',why:'x',x:40,y:40}]};__subs.forEach(f=>f())}""")
        g.select_option("#which", "badimg1")
        g.wait_for_selector("#noPhoto:visible")
        check("photo: one that can't load says so", "couldn't be loaded" in g.inner_text("#noPhoto") and not g.is_visible("#photo"))
        g.select_option("#which", "noimg1")
        check("photo: older shelves explain why", "wasn't saved" in g.inner_text("#noPhoto"))
        g.evaluate("window.__images=0")
        g.set_input_files("#photoAgain", [photo])
        g.wait_for_function("__docs['shelves/noimg1'].img")
        check("photo: added back with its numbers, not read again", g.is_visible("#photo") and g.locator(".pin").count() == 1 and g.evaluate("__images") == 0)
        g.click("#delShelf")
        g.click("#toast button")
        g.wait_for_timeout(500)
        check("photo: undo keeps it", not g.evaluate("window.__gone") and g.evaluate("!!__docs['shelves/noimg1']"))
        g.select_option("#which", "noimg1")
        g.click("#delShelf")
        g.wait_for_function("(window.__gone||[]).length===1")
        check("photo: deleted with its shelf", True)
        g.evaluate("window.__photoFail='quota_or_state'")
        g.set_input_files("#shelfFile", [photo])
        g.wait_for_function("document.querySelector('#near').innerText.includes('storage is full')")
        check("photo: a failed save is reported, and still shows now", g.is_visible("#photo"))
        g.close()

        # two shelves in each photo of a side
        c6 = b.new_context(viewport={"width": 390, "height": 844})
        g = page(c6)
        g.evaluate("""()=>{const d=new Date(),y=[d.getFullYear(),d.getMonth()+1,d.getDate()].map(n=>String(n).padStart(2,'0')).join('-');
              [['a1','A',2],['a2','A',2],['b1','B',2]].forEach(([id,side,n],k)=>{__docs['shelves/'+id]={at:Date.now()-9e5+k*1e3,day:y,side,name:'Side '+side,unread:0,cut:0,
                books:Array.from({length:n},(_,i)=>({r:i+1,n:1,t:'Book '+id+i,a:'',u:0,st:'pull',why:'x'}))};});__subs.forEach(f=>f());}""")
        tab(g, "daily")
        look, pics = g.inner_text("#dayLook"), g.inner_text("#dayPhotos")
        check("daily: second photo carries on at shelf 3", all(f"Side A, shelf {n}, book 1" in look for n in (1, 2, 3, 4)) and "photo" not in look, look)
        check("daily: Open and Delete fit their buttons", g.evaluate("()=>[...document.querySelectorAll('#dayPhotos button')].every(b=>b.scrollWidth<=b.clientWidth)"))
        faint = """()=>{const lum=c=>{const v=c.match(/[\\d.]+/g).slice(0,3).map(x=>x/255).map(x=>x<=.04045?x/12.92:((x+.055)/1.055)**2.4);return .2126*v[0]+.7152*v[1]+.0722*v[2]};
          const bg=e=>{for(;e;e=e.parentElement){const c=getComputedStyle(e).backgroundColor;if(!/, 0\\)$/.test(c)&&c!=='transparent')return c}return 'rgb(255,255,255)'};
          return [...document.querySelectorAll('button,.btn')].filter(e=>!e.disabled&&e.textContent.trim()).filter(e=>{const a=lum(getComputedStyle(e).color),b=lum(bg(e));return (Math.max(a,b)+.05)/(Math.min(a,b)+.05)<4.5}).map(e=>e.textContent.trim().slice(0,30))}"""
        for scheme in ("light", "dark"):
            g.emulate_media(color_scheme=scheme)
            faded = g.evaluate(faint)
            check(f"every button is readable, {scheme}", faded == [], faded)
        g.emulate_media(color_scheme="light")
        check("daily: the other side starts at shelf 1", "Side B, shelf 1, book 1" in look and "Side B, shelf 3" not in look, look)
        check("daily: photos say which shelves they show", "Shelves 1 to 2" in pics and "Shelves 3 to 4" in pics, pics)
        g.close()

        # smaller minimum for trade-ins, results from BookScouter, stacks, books seen before, sales, backup
        c7 = b.new_context(viewport={"width": 390, "height": 844})
        g = page(c7, reply="1|Early Childhood|Pearson|S|\n1|Zoo Animals|Patterson|S|\n2|Lost Trails|Smith|S|40,40 Regional history\n2|Left Behind Once|Jones|S|\nEND|0")
        js = g.evaluate
        A1, B1, C1 = "9780138049546", "9780878576135", "9780531100561"
        rr = "{fee:15,ship:5.5,min:2,extra:3,tmin:1}"
        check("trade-in minimum: $3 offer at $2 is a buy at $1, not at $2", js(f"[judge({{offer:3,paid:2}},{rr}).k, judge({{offer:3,paid:2}},{{...{rr},tmin:''}}).k, judge({{offer:3,paid:2}},{{...{rr},tmin:undefined}}).k, judge({{sold:9.9,paid:2}},{rr}).k]") == ["trade", "", "", ""])
        rs = lambda t, pick=None: js("([t,p])=>{const r=readScout(t,p??undefined);return {m:Object.fromEntries([...r.map].map(([k,v])=>[k,[v.p,v.w]])),col:r.col,cols:r.cols.length,lost:r.lost}}", [t, pick])
        x = rs(f'ISBN,Title,"Best Offer",Vendor,List Price\r\n{A1},"Early, Childhood",$18.50,BooksRun,$120.00\r\n{B1},Zoo,0.00,,9.99\r\n')
        check("results: best offer column, not list price", x["m"] == {A1: [18.5, "BooksRun"], B1: [0, ""]} and x["col"] == 2, x)
        check("results: another column can be chosen", rs(f"ISBN,Best Offer,Amazon Price\n{A1},5.00,40.00", "2")["m"][A1][0] == 40)
        x = rs(f"Report\n\nISBN13\tValoreBooks\tBooksRun\n{A1}\t4.10\t6.25\n{B1}\t\t1.00")
        check("results: one column per buyer takes the highest", x["m"] == {A1: [6.25, "BooksRun"], B1: [1, "BooksRun"]} and x["col"] == "max", x)
        check("results: one row per buyer takes the highest", rs(f"isbn,vendor,price\n{A1},X,2\n{A1},Y,7\n{A1},Z,3")["m"] == {A1: [7, "Y"]})
        check("results: no header, ISBN-10 and Excel text cells", rs(f'="{A1}",3.25\n0531100561,1.50')["m"] == {A1: [3.25, ""], C1: [1.5, ""]})
        check("results: pasted page text", rs(f"Early Childhood\nISBN: 978-0-13-804954-6\nSell for $12.40\nZoo {B1}\nNo offers")["m"] == {A1: [12.4, ""], B1: [0, ""]})
        x = rs("ISBN,Price\n9.78014E+12,5.00")
        check("results: shortened ISBNs are noticed", x["m"] == {} and x["lost"], x)
        check("results: junk is harmless", rs("")["m"] == {} and rs('a,"b\n<img>')["m"] == {})

        js("""()=>{const at=Date.now()-864e5*2;
          __docs['shelves/old1']={at,name:'Old shelf',unread:0,cut:0,books:[{r:1,n:1,t:'Left Behind Once',a:'Sam Jones',u:0,st:'skip',o:{g:.2,lo:.2,y:'2001',i:'9780804429573',n:1,c:1}},{r:1,n:2,t:'Zoo Animals',a:'Other Person',u:0,st:'',o:{s:'no_match'}},{r:1,n:3,t:'Lost Trails',a:'Smith',u:0,st:'got'}]};__subs.forEach(f=>f());}""")
        js("window.__offers={'Early Childhood':" + ok % ("0.5", "Early Childhood", A1, "3") + ",'Zoo Animals':" + ok % ("0.1", "Zoo Animals", B1, "0.1") + ",'Lost Trails':{status:'no_offer',editions:1,checked:1,isbn:'" + C1 + "'}}")
        tab(g, "daily")
        g.set_input_files("[data-side=A]", [photo])
        g.wait_for_function("document.querySelector('#d-isbn').textContent==='3' && document.querySelector('#priceSt').hidden && document.querySelector('#offerSt').hidden")
        sent = [x["title"] for m in js("__mcp") if m[1] == "value_titles" for x in m[2]["books"]]
        check("seen before: not looked up again, others are", "Left Behind Once" not in sent and "Zoo Animals" in sent, sent)
        check("seen before: says what happened", "picked one up" in g.inner_text("#dayLook") and "2 books seen on an earlier day" in g.inner_text("#dayNote"), g.inner_text("#dayLook") + g.inner_text("#dayNote"))
        check("a $3 offer is left at a $2 minimum", "Early Childhood" not in g.inner_text("#dayLook"))
        tab(g, "profit")
        check("trade-in minimum starts the same", g.input_value("#p-tmin") == "2" and "$4.00" in g.inner_text("#m-table"))
        g.fill("#p-tmin", "1")
        check("trade-in minimum in the table and the shelf note", "$3.00" in g.inner_text("#m-table") and "trade in for $3.00" in g.text_content("#need"), g.text_content("#need"))
        g.fill("#m-sold", "8")
        g.fill("#m-offer", "2.50")
        check("both minimums are named", "$2.00 on eBay or $1.00 for a trade-in" in g.inner_text("#m-out"), g.inner_text("#m-out"))
        tab(g, "daily")
        check("then the $3 offer is worth a look", "Early Childhood" in g.inner_text("#dayLook") and "up to $3.00" in g.inner_text("#dayLook"), g.inner_text("#dayLook"))
        g.click("#dayLook [data-skip] >> nth=0")
        g.click("#toast button")

        f = f"ISBN,Title,Best Offer,Second Offer,Vendor\n{A1},Early,18.00,17.00,<b>Buyer & Co</b>\n{B1},Zoo,0,0,\n{C1},Lost,9.50,1.00,Other\n9780804429573,Left,1,1,Q\n9781861972712,Nope,3,1,Q\n".encode()
        g.set_input_files("#scoutFile", [{"name": "r.csv", "mimeType": "text/csv", "buffer": f}])
        g.wait_for_function("document.querySelector('#scoutNote').innerText.includes('5 ISBNs read')")
        note, look = g.inner_text("#scoutNote"), g.inner_text("#dayLook")
        check("results reach their books", "4 matched" in note and "3 with a buyer" in note and "1 didn't match" in note, note)
        check("results sort the pull list, with the place", look.index("Early Childhood") < look.index("Lost Trails") and "up to $18.00" in look and "up to $9.50" in look and "Side A, shelf 1, book 1" in look, look)
        check("buyer names are shown as text", "<b>Buyer & Co</b>" in look)
        g.select_option("#scoutCol", "3")
        check("another price column", "up to $17.00" in g.inner_text("#dayLook"), g.inner_text("#dayLook"))
        g.select_option("#scoutCol", "2")
        g.click("#scoutPaste summary")
        g.fill("#scoutText", "nothing useful")
        g.click("#scoutGo")
        check("no ISBNs is reported", "No ISBNs" in g.inner_text("#scoutNote") and "up to $18.00" in g.inner_text("#dayLook"))
        if a.shots:
            g.evaluate("document.querySelector('#toast').hidden=true")
            g.screenshot(path=f"{a.shots}/results.png", full_page=True)

        # a stack of barcodes
        tab(g, "barcode")
        g.check("#fast")
        type_in = lambda i: (g.fill("#isbnIn", i), g.click("#typed button"), g.wait_for_function("!document.querySelector('#stackL').innerText.includes('Checking')"))
        js("window.__isbn={status:'ok',isbn:'x',title:'Early Childhood',author:'Bredekamp',year:'2020',offer:{average:2,good:3,new:4}}")
        type_in(A1)
        st = g.inner_text("#stackL")
        check("stack: a good one goes in the cart, at the better price", "In your cart" in st and "makes $16.00" in st and "1 in your cart" in g.inner_text("#stackN"), st)
        js("window.__isbn={status:'ok',isbn:'x',title:'Dull Book',author:'',year:'',offer:{average:0,good:0.2,new:0.3}}")
        type_in(B1)
        check("stack: a poor one stays out", "No trade-in profit" in g.inner_text("#stackL li >> nth=0") and "2 books scanned, 1 in your cart" in g.inner_text("#stackN"), g.inner_text("#stackL"))
        type_in(B1)
        check("stack: the same book counts once", g.locator("#stackL li").count() == 2 and "Already in this stack" in g.inner_text("#backSt"))
        js("window.__mcpFail={code:'server_unavailable'}")
        type_in(C1)
        check("stack: a failed check can be retried", g.is_visible("[data-again]"))
        js("window.__mcpFail=null;window.__isbn=undefined")
        g.click("[data-again]")
        g.wait_for_function("document.querySelector('#stackL li').innerText.includes('makes $7.50')")
        check("stack: BookScouter's price is used when BooksRun has none", "2 in your cart" in g.inner_text("#stackN"))
        big = "()=>[...document.querySelectorAll('.tag,.big,.verdict strong')].map(e=>e.textContent.trim())"
        plain = {"Buy", "Sell", "Maybe", "Leave", "Not sure", "Checking", "BUY", "LEAVE", "CHECKING", "NOT YET", "NOT SURE YET"}
        check("large print is one simple word everywhere", set(js(big)) <= plain and {"Buy", "Maybe", "Leave"} <= set(js(big)), set(js(big)) - plain)
        if a.shots:
            g.evaluate("scrollTo(0,0)")
            g.screenshot(path=f"{a.shots}/stack.png", full_page=True)
        tab(g, "daily")
        check("a scanned copy is a sure buy", "Trade in, makes $16.00" in g.inner_text("#dayLook"), g.inner_text("#dayLook"))
        tab(g, "barcode")
        g.click("[data-stack] >> nth=1")
        check("stack: open one book", g.input_value("#b-t") == "Dull Book" and not g.is_checked("#fast") and g.is_visible("#bk"))

        js("window.__isbn={status:'ok',isbn:'x',title:'A Place Called Gethsemane',author:'Grey',year:'2025',offer:{average:.37,good:.37,new:.37}}")
        g.fill("#isbnIn", "9781639934027")
        g.click("#typed button")
        g.wait_for_function("document.querySelector('#verdict').innerText.includes('NOT YET')")
        vt = g.inner_text("#verdict")
        check("a low offer says no trade-in and what eBay must bring", "$0.37 offer is too low" in vt and "$11.18 or more" in vt and "NOT SURE" not in vt, vt)
        g.fill("#b-sold", "11.18")
        check("that eBay price is enough", "BUY" in g.inner_text("#verdict"))
        g.fill("#b-sold", "11.16")
        check("a little less is not", "LEAVE" in g.inner_text("#verdict"))

        # bought and sold
        tab(g, "cart")
        check("cart has the two good ones", g.locator("#cart li").count() == 2 and "these 2 books" in g.inner_text("#bought"))
        g.click("#bought")
        check("bought books leave the cart", "Your cart is empty" in g.inner_text("#cart") and "not sold yet (2)" in g.inner_text("#ownT") and "$4.00" in g.inner_text("#ownNote") and g.inner_text("#own .tag >> nth=0") == "Sell", g.inner_text("#own"))
        g.click("#toast button")
        check("bought can be undone", g.locator("#cart li").count() == 2 and not g.is_visible("#ownBox"))
        g.click("#bought")
        g.click("[data-sell] >> nth=0")
        check("sale form starts with the plan", g.input_value("#s-how") == "trade" and g.is_visible("#sell"))
        g.click("#sellGo")
        check("an amount is needed", "Type the money" in g.inner_text("#toast") and g.is_visible("#sell"))
        g.fill("#s-got", "17.25")
        g.select_option("#s-kind", "Textbook")
        g.click("#sellGo")
        g.click("[data-sell] >> nth=0")
        g.fill("#s-got", "0")
        g.click("#sellGo")
        by = g.inner_text("#soldBy")
        check("real profit, with a loss counted", [x.strip() for x in g.inner_text("#soldTot").split("\n") if x.strip()] == ["2", "books sold", "$13.25", "real profit", "$13.25", "this month"], g.inner_text("#soldTot"))
        check("profit by kind", "Textbook" in by and "$15.25" in by and "Not sure" in by and "-$2.00" in by and not g.is_visible("#ownBox"), by)
        if a.shots:
            g.evaluate("document.querySelector('#toast').hidden=true")
            g.click("#soldBox summary")
            g.screenshot(path=f"{a.shots}/sold_books.png", full_page=True)
            g.click("#soldBox summary")
        g.click("#saveAll")
        g.wait_for_timeout(50)
        f = js("__saved.at(-1).data")
        check("every book is in the file", "Traded in,Textbook,17.25,15.25" in f and f.count("Sold,") >= 2, f)
        g.click("#soldBox summary")
        g.click("[data-unsell] >> nth=0")
        check("a sale can be taken back", "not sold yet (1)" in g.inner_text("#ownT"))
        tab(g, "barcode")
        g.fill("#isbnIn", A1)
        g.click("#typed button")
        check("another copy of a sold book is a new book", "bought this book before" in g.inner_text("#toast") and g.inner_text("#add") == "Add to cart")

        # backup
        tab(g, "profit")
        g.click("#backup")
        g.wait_for_timeout(700)
        f, docs = js("__saved.at(-1)"), js("__docs")
        check("backup is one JSON file", f["filename"].endswith(".json") and len(json.loads(f["data"])["cart"]) == 2, f["filename"])
        g.set_input_files("#restore", [{"name": "x.json", "mimeType": "application/json", "buffer": b'{"app":"other"}'}])
        g.wait_for_function("document.querySelector('#backNote').innerText.includes('isn')")
        old = json.loads(f["data"])
        old["cart"]["evil1"] = {"isbn": "", "t": "<img src=x onerror=window.pwned=1>", "at": 5, "sc": {"n": 1, "by": "title", "s": [{"p": 1, "t": "x", "u": "javascript:alert(1)"}]}}
        old["cart"]["../bad"] = {"t": "no"}
        g.close()
        c8 = b.new_context(viewport={"width": 390, "height": 844})
        g = page(c8)
        js = g.evaluate
        tab(g, "profit")
        g.wait_for_function("document.querySelector('#sync').innerText.includes('Saved to your account')")
        send = lambda: g.set_input_files("#restore", [{"name": "x.json", "mimeType": "application/json", "buffer": json.dumps(old).encode()}])
        send()
        g.wait_for_function("document.querySelector('#backNote').innerText.includes('Added back')")
        check("restore into an empty page", "2 shelf photos and 3 books" in g.inner_text("#backNote") and g.input_value("#p-tmin") == "1", g.inner_text("#backNote"))
        g.wait_for_timeout(900)
        now = js("__docs")
        check("restored exactly", all(now.get(k) == v for k, v in docs.items() if k.startswith(("cart/", "shelves/"))) and "cart/../bad" not in now)
        tab(g, "cart")
        check("a tampered backup stays harmless", js("window.pwned") is None and js("__docs['cart/evil1'].sc.s[0].u") == "")
        g.click("[data-rm] >> nth=0")
        send()
        g.wait_for_function("document.querySelector('#backNote').textContent.includes('and 1 book.')")
        check("restoring again adds only what is missing", js("Object.keys(__docs).length") >= 5)
        g.close()

        # BooksRun offers through the connector
        c4 = b.new_context(viewport={"width": 390, "height": 844})
        g = page(c4, reply="1|Early Childhood|Bredekamp|S|\n1|Zoo|James Patterson|S|\n1|Outliers|Gladwell|S|\n1|Nursing Basics||S|\n1|...of Willow Creek||U|\n1|Willow...||U|\n1|Power Plants|ONeill|S|50,50 Specialist guide\nEND|0")
        js = g.evaluate
        ed = "{status:'ok',editions:%d,checked:%d,unsure:false,low:%s,best:{title:'%s',year:'%s',isbn:'9780531100561',good:%s}}"
        js("window.__offers={'Early Childhood':" + ed % (2, 2, "0.3", "Early Childhood: Practice", "2023", "73.23") + ",'Zoo':" + ed % (1, 1, "0.3", "Zoo", "2016", "0.3")
           + ",'Outliers':" + ed % (1, 1, "90", "The Penguin Gladwell", "2019", "90") + ",'Nursing Basics':" + ed % (2, 2, "20", "Nursing Basics", "2021", "25") + ",'of Willow Creek':" + ed % (1, 1, "40", "Ladies of Willow Creek", "2020", "40") + "};window.__mcpFail={code:'server_unavailable',retryable:true,retryAfterMs:30,once:1}")
        g.set_input_files("#shelfFile", [photo])
        g.wait_for_selector("#look .tag.trade")
        g.wait_for_function("document.querySelector('#offerSt').hidden && document.querySelector('#priceSt').hidden")
        sent = [c for c in js("__mcp") if c[1] == "value_titles"][-1]
        check("picks and textbooks go first, by themselves", sent[0] == "Book prices" and [x["title"] for x in sent[2]["books"]] == ["Early Childhood", "Nursing Basics", "Power Plants"], sent)
        check("the rest wait for a tap", g.inner_text("#offers") == "Check the other 3 titles with BooksRun", g.inner_text("#offers"))
        g.click("#offers")
        g.wait_for_function("document.querySelector('#look').innerText.includes('up to $40.00') && document.querySelector('#offerSt').hidden")
        look = g.inner_text("#look")
        calls = js("__mcp")
        sent = [c for c in calls if c[1] == "value_titles"][-1]
        check("every other readable title is sent, once", [x["title"] for x in sent[2]["books"]] == ["Zoo", "Outliers", "of Willow Creek"] and not g.is_visible("#offers"), sent)
        check("server woken during the read", [c[1] for c in calls][0] == "value_isbn")
        check("possible trade-in names the edition", "up to $73.23" in look and "2023 edition" in look and "$0.30" in look, look)
        check("sure trade-in", "makes $18.00 or more" in look and g.inner_text("#c-buy") == "1", look)
        check("unsure title is marked and not a sure buy", "up to $40.00" in look and "Title unsure" in look, look)
        check("wrong book's offer ignored", "Outliers" not in look and "Zoo" not in look, look)
        check("best offer first", "Early Childhood" in g.inner_text("#look li >> nth=0"))
        check("only Claude's picks use web search", js("__priceCalls") == 1)
        if a.shots:
            g.screenshot(path=f"{a.shots}/offers.png", full_page=True)
        n = len(js("__mcp"))
        g.set_input_files("#shelfFile", [photo])
        g.wait_for_function("document.querySelectorAll('#which option').length===2 && document.querySelector('#offerSt').hidden && document.querySelector('#scanSt').hidden")
        check("the same shelf again costs no title lookups", not [c for c in js("__mcp")[n:] if c[1] == "value_titles"], js("__mcp")[n:])
        js("window.__reply='1|Harbor Pilots|Wiley|S|\\n1|Mountain Weather|Wiley|S|\\n1|Clock Repair|Wiley|S|\\nEND|0'")
        js("window.__limit=2;window.limitWait=300")
        g.set_input_files("#shelfFile", [photo])
        g.wait_for_function("document.querySelector('#offerSt').innerText.includes('tries again in a minute')")
        g.wait_for_function("document.querySelector('#offerSt').hidden && document.querySelector('#priceSt').hidden && document.querySelector('#scanSt').hidden")
        check("carries on after the per-minute limit", js("__limit") == 0 and not g.is_visible("#offers"))
        g.click("#delShelf")
        js("window.__offers['Ladies of Willow Creek']=window.__offers['of Willow Creek']")
        g.click("#fixBox summary")
        g.fill("#fix input >> nth=0", "Ladies of Willow Creek")
        g.click("[data-ok] >> nth=0")
        g.wait_for_function("document.querySelector('#look').innerText.includes('makes $38.00 or more')")
        check("fixed title is checked again", js("__mcp.at(-1)[2].books.map(b=>b.title)") == ["Ladies of Willow Creek"] and "Title unsure" not in g.inner_text("#look"))
        g.fill("#r-cost", "72")
        check("store price changes offers", "up to $73.23" not in g.inner_text("#look") and "or trade in for $74.00" in g.inner_text("#need"))
        g.fill("#r-cost", "1")
        tab(g, "pull")
        check("trade-ins on the pull list", "Early Childhood" in g.inner_text("#pull") and "Nursing" in g.inner_text("#pull"))
        g.click("#pull [data-skip='0']")
        check("skip a trade-in", "Early Childhood" not in g.inner_text("#pull"))
        g.click("#toast button")
        tab(g, "shelf")
        g.set_input_files("#shelfFile", [photo])
        g.wait_for_function("document.querySelectorAll('#which option').length===2 && document.querySelector('#offerSt').hidden && document.querySelector('#priceSt').hidden")
        tab(g, "pull")
        check("overlapping photo adds no repeats", g.inner_text("#pull").count("Early Childhood") == 1 and g.inner_text("#pull").count("Nursing") == 1, g.inner_text("#pull"))
        tab(g, "barcode")
        js("window.__isbn={status:'ok',isbn:'9780531100561',title:'Early childhood: practice',author:'Bredekamp',year:'2023',offer:{average:58.58,good:73.23,new:74.69}}")
        g.fill("#isbnIn", "9780531100561")
        g.click("#typed button")
        g.wait_for_function("document.querySelector('#br').textContent.includes('$73.23')")
        check("barcode fills offer, title and verdict", g.input_value("#b-offer") == "73.23" and g.input_value("#b-t") == "Early Childhood" and "Trade in" in g.inner_text("#verdict") and "$72.23" in g.inner_text("#verdict"), g.inner_text("#bk"))
        if a.shots:
            g.screenshot(path=f"{a.shots}/offer_isbn.png", full_page=True)
        g.fill("#b-offer", "50")
        g.click("#add")
        g.click("#add")
        g.click("[data-edit]")
        check("own number and offer kept in cart", g.input_value("#b-offer") == "50" and "$73.23" in g.inner_text("#br"))
        js("window.__isbn=null")
        g.fill("#isbnIn", "9780804429573")
        g.click("#typed button")
        g.wait_for_function("document.querySelector('#br').textContent.includes('list this ISBN')")
        check("unlisted ISBN is not called worthless", g.input_value("#b-offer") == "" and "NOT SURE YET" in g.inner_text("#verdict"))
        js("window.__isbn={status:'error',message:'BooksRun did not answer'}")
        g.fill("#isbnIn", "9780138049546")
        g.click("#typed button")
        g.wait_for_selector("#brGo:visible")
        check("failed offer is reported", "did not answer" in g.inner_text("#br"))
        js("window.__isbn={status:'ok',title:'<b>x</b>',offer:{average:0,good:0,new:0}}")
        g.click("#brGo")
        g.wait_for_function("document.querySelector('#br').textContent.includes('paying')")
        check("retry works, zero offer explained", g.input_value("#b-offer") == "")
        g.fill("#isbnIn", "9780531100585")
        n0 = js("__mcp.filter(c=>c[1]==='value_sold').length")
        g.click("#typed button")
        g.wait_for_timeout(150)
        check("no sold search until asked", n0 == 0 and js("__mcp.filter(c=>c[1]==='value_sold').length") == 0 and g.inner_text("#soldGo") == "Check eBay sold prices")
        js("window.__sold={status:'none',by:'isbn',count:0,ignored:0,left:91}")
        g.click("#soldGo")
        g.wait_for_function("document.querySelector('#sales').textContent.includes('No recent')")
        check("no sales is not called worthless", "91 free searches left" in g.inner_text("#sales") and g.input_value("#b-sold") == "" and g.inner_text("#soldGo") == "Search sold prices by title")
        g.fill("#b-t", "Cookie Cookbook")
        js("window.__sold={status:'ok',by:'title',count:2,ignored:3,left:1,typical:14.93,low:13.85,high:16,sales:[{total:16,date:'2026-12-11',condition:'Good',title:'<i>Cookie</i> Cookbook',url:'https://www.ebay.com/itm/1'},{total:13.85,date:'2026-11-18',condition:'',title:'Cookie',url:'javascript:alert(1)'}]}")
        g.click("#soldGo")
        g.wait_for_function("document.querySelector('#sales').textContent.includes('$14.93')")
        s = g.inner_text("#sales")
        check("sold prices fill in and decide", g.input_value("#b-sold") == "14.93" and "List on eBay" in g.inner_text("#verdict") and "rough guide" in s and "1 free search left" in s and not g.is_visible("#soldGo"), s)
        check("second search is by title", js("__mcp.at(-1)[2]") == {"title": "Cookie Cookbook", "author": ""})
        check("sales listed safely", g.locator("#saleL li").count() == 2 and g.locator("#saleL a").count() == 1 and "<i>" in g.inner_text("#saleL"))
        if a.shots:
            g.locator("#bk").screenshot(path=f"{a.shots}/sold.png")
        g.fill("#isbnIn", "9780531100592")
        g.click("#typed button")
        check("sales cleared for the next book", g.inner_text("#sales") == "" and g.locator("#saleL li").count() == 0)
        g.fill("#b-sold", "5")
        g.click("#soldGo")
        g.wait_for_function("document.querySelector('#sales').textContent.includes('$14.93')")
        check("typed price is kept", g.input_value("#b-sold") == "5")
        g.fill("#isbnIn", "9780804429573")
        g.click("#typed button")
        js("window.__sold={status:'error',message:'The monthly SoldComps searches are used up'}")
        g.click("#soldGo")
        g.wait_for_function("document.querySelector('#sales').textContent.includes('used up')")
        check("used-up searches reported", g.is_visible("#soldGo"))
        for code, text in (("server_not_connected", 'Add the "Book prices" connector'), ("needs_reauth", "Reconnect Book prices"), ("not_in_manifest", "allowed to use Book prices")):
            js(f"window.__mcpFail={{code:'{code}'}}")
            g.fill("#isbnIn", "9780134093413")
            g.click("#typed button")
            g.wait_for_selector("#brGo:visible")
            check(f"message, {code}", text in g.inner_text("#br"), g.inner_text("#br"))
        for t in ("shelf", "pull", "barcode"):
            tab(g, t)
            check(f"offers: no sideways scroll, {t}", js_over(g) <= 0)
        c4.close()

        # no Claude, no account
        c2 = b.new_context(viewport={"width": 360, "height": 740}, color_scheme="dark")
        g = page(c2, mock=False)
        g.set_input_files("#shelfFile", [photo])
        g.wait_for_selector("#scanSt.err")
        check("works without Claude", "can't send photos" in g.inner_text("#scanSt") and "browser only" in g.inner_text("#sync"))
        for t in ("shelf", "pull", "barcode", "cart", "profit"):
            tab(g, t)
            check(f"no sideways scroll, {t}", js_over(g) <= 0)
        c2.close()

        if a.reply and a.photo:   # a real reply over its real photo, for looking at
            c3 = b.new_context(viewport={"width": 720, "height": 1500})
            g = page(c3, reply=Path(a.reply).read_text(encoding="utf-8"))
            g.set_input_files("#shelfFile", a.photo)
            g.wait_for_selector("#shelfOne:not([hidden])")
            g.wait_for_timeout(400)
            check("real reply: no sideways scroll", js_over(g) <= 0)
            js2 = "document.querySelector('#photo').style.maxHeight='none'"
            g.evaluate(js2)
            g.screenshot(path=f"{a.shots}/real.png", full_page=True)
        check("no page errors", not errs, errs)
        b.close()
    print(f"\n{len(bad)} failed" if bad else "\nall passed")
    raise SystemExit(bool(bad))


def js_over(g):
    return g.evaluate("document.documentElement.scrollWidth-innerWidth")


if __name__ == "__main__":
    main()
