"""Two phones sharing the web app, in real browsers, with stand-ins for Claude and the price services.

    LD_LIBRARY_PATH=<nss libs> python test_phones.py [--shots DIR]
"""
import argparse
import io
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

import uvicorn
from PIL import Image
from playwright.sync_api import sync_playwright

import web
from test_web import PW, SECRET, Claude, Prices

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from test_scanner import cover, ean  # noqa: E402

ISBN = "9780531100561"


def film(path):                          # a camera pointed at a barcode
    im = Image.new("RGB", (1280, 720), (120, 90, 70))
    b = ean(ISBN, 5, 220).convert("RGB")
    im.paste(b, ((1280 - b.width) // 2, 200))
    f = io.BytesIO()
    im.save(f, "JPEG", quality=90)
    path.write_bytes(f.getvalue() * 10)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--shots")
    a = ap.parse_args()
    bad, errs = [], []

    def check(name, ok, info=""):
        print(("ok    " if ok else "FAIL  ") + name + (f"  {info}" if info and not ok else ""))
        if not ok:
            bad.append(name)

    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as p:
        film(Path(tmp) / "cam.mjpeg")
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        claude = Claude("1|Growth of Cities|Hanmer|S|33,48 Older school nonfiction\n1|Zoo|Patterson|S|\n2|Bird Guide|Turner|S|60,60 Specialist\nEND|1", wait=.02)
        srv = uvicorn.Server(uvicorn.Config(web.build(Prices(), claude, tmp + "/data", PW, SECRET, https=False), log_level="warning"))
        threading.Thread(target=srv.run, kwargs={"sockets": [s]}, daemon=True).start()
        url = f"http://localhost:{s.getsockname()[1]}/"
        b = p.chromium.launch(args=["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream", f"--use-file-for-fake-video-capture={tmp}/cam.mjpeg"])

        def phone():
            g = b.new_context(viewport={"width": 390, "height": 844}, permissions=["camera"]).new_page()
            g.set_default_timeout(15000)
            g.on("pageerror", lambda e: errs.append(str(e)))
            g.on("console", lambda m: errs.append(m.text) if "Content Security" in m.text else None)
            g.goto(url)
            return g

        def tab(g, t):
            g.click(f'nav a[href="#{t}"]')

        def text(g, sel, want):
            try:
                g.wait_for_function("([s,w])=>document.querySelector(s)?.innerText.includes(w)", arg=[sel, want], timeout=12000)
                return True
            except Exception:
                return False

        A, B = phone(), phone()
        A.fill("input[type=password]", "wrong password")
        A.click("button")
        check("wrong password refused", "not right" in A.inner_text("body"))
        for g in (A, B):
            g.fill("input[type=password]", PW)
            g.click("button")
            check("signed in, list connected", text(g, "#sync", "Saved to your shared list"), g.inner_text("body")[:200])
        check("cost shown, not Claude plan", "$10.00" in A.inner_text("#v-shelf") and "Claude plan" not in A.inner_text("#v-shelf"), A.inner_text("#v-shelf")[:300])
        check("not marked as the test version", "test" not in A.inner_text("h1"))

        A.set_input_files("#shelfFile", [cover("", 6)])
        check("shelf read on one phone shows on the other", text(A, "#look", "Growth of Cities") and text(B, "#look", "Growth of Cities"))
        saved = "()=>{const i=document.querySelector('#photoImg');return i.offsetParent&&i.complete&&i.naturalWidth>0&&i.getAttribute('src').startsWith('/_blob/')&&document.querySelectorAll('.pin').length===2}"
        B.wait_for_function(saved)
        check("the photo and its numbers show on the other phone", True)
        A.reload()
        A.wait_for_function(saved)
        check("and after a reload", True)
        check("5 images sent", len(claude.calls[0]["messages"][0]["content"]) == 6)
        check("no web-search error", text(A, "#offerSt", "") and not A.is_visible("#priceSt") and not A.is_visible("#price"))
        check("spending updated", text(A, "#use", "$0.07"), A.inner_text("#use"))
        # both tick at the same moment, before either has heard from the other
        tab(A, "pull")
        tab(B, "pull")
        A.wait_for_selector("#pull input >> nth=1")
        A.check("#pull input >> nth=0")
        B.check("#pull input >> nth=1")
        both = "()=>document.querySelectorAll('#pull li.done').length===2"
        A.wait_for_function(both)
        B.wait_for_function(both)
        check("both phones' ticks are kept", True)

        tab(A, "barcode")
        A.click("#live")
        check("camera finds the barcode", text(A, "#b-isbn", ISBN), A.inner_text("#camNote"))
        check("big answer", text(A, "#verdict", "BUY") and "Trade in, makes $7.00" in A.inner_text("#verdict"), A.inner_text("#verdict"))
        check("camera is off afterwards", A.evaluate("()=>!document.querySelector('#vid').srcObject") and not A.is_visible("#cam"))
        A.select_option("#b-cond", "a")
        check("worn copy lowers the offer", A.input_value("#b-offer") == "6.00" and "makes $4.00" in A.inner_text("#verdict"), A.inner_text("#verdict"))
        if a.shots:
            A.evaluate("()=>scrollTo(0,0)")
            A.screenshot(path=f"{a.shots}/web_scan.png", full_page=True)
        A.fill("#b-t", "Growth")
        A.click("#add")
        tab(B, "cart")
        check("cart is shared", text(B, "#cart", "Growth"))
        # B edits the price while A still has the book open; then A edits another field
        B.click("[data-edit]")
        B.fill("#b-paid", "1")
        A.wait_for_function("()=>document.querySelector('#b-paid').value==='1'", timeout=12000)
        A.fill("#b-sold", "30")
        check("edits to different fields both stay", text(B, "#verdict", "List on eBay") and B.input_value("#b-paid") == "1" and B.input_value("#b-sold") == "30", B.inner_text("#verdict"))
        A.click("#again")
        check("next book opens the camera again", text(A, "#b-isbn", ISBN))

        # a stack: the camera stays on and the good one goes in the shared cart by itself
        tab(A, "cart")
        A.click("[data-rm]")
        tab(A, "barcode")
        A.check("#fast")
        A.click("#live")
        check("stack: the camera adds the book", text(A, "#stackL", "In your cart"), A.inner_text("#stack") + A.inner_text("#camNote"))
        A.wait_for_timeout(1200)
        check("stack: the camera stays on, one book counted once", A.is_visible("#cam") and A.locator("#stackL li").count() == 1)
        A.click("#camStop")
        tab(B, "cart")
        B.wait_for_function("()=>{const t=document.querySelector('#cart').innerText;return t.includes('Trade in')&&!t.includes('Growth')}")
        check("stack: the other phone sees it", B.locator("#cart li").count() == 1, B.inner_text("#cart"))
        B.click("#bought")
        B.click("[data-sell]")
        B.fill("#s-got", "9.50")
        B.click("#sellGo")
        tab(A, "cart")
        check("a sale is shared", text(A, "#soldTot", "$7.50"), A.inner_text("#v-cart"))
        B.click("#soldBox summary")
        B.click("[data-unsell]")
        text(A, "#ownT", "(1)")
        # one phone removes a book in the same moment the other sells it
        B.wait_for_timeout(700)
        A.click("#ownBox [data-rm]")
        A.wait_for_timeout(700)
        B.evaluate("""()=>{const b=document.querySelector('#ownBox [data-sell]');if(b){b.click();document.querySelector('#s-got').value='5';document.querySelector('#sellGo').click()}}""")
        check("a change to a removed book is reported, not lost quietly", text(B, "#toast", "wasn't kept") or not B.is_visible("#ownBox"), B.inner_text("#toast"))
        tab(A, "barcode")
        A.uncheck("#fast")
        A.fill("#isbnIn", ISBN)
        A.click("#typed button")
        text(A, "#verdict", "BUY")
        A.fill("#b-t", "Growth")
        A.fill("#b-paid", "1")
        A.fill("#b-sold", "30")
        A.click("#add")
        tab(B, "cart")
        text(B, "#cart", "Growth")
        B.click("[data-edit]")

        B.context.set_offline(True)
        B.fill("#b-sold", "40")
        check("no signal is reported", text(B, "#sync", "Not saved to your shared list yet"))
        tab(A, "profit")
        A.fill("#r-fee", "10")
        B.context.set_offline(False)
        check("sent when the signal returns", text(B, "#sync", "Saved to your shared list"))
        B.wait_for_function("()=>document.querySelector('#r-fee').value==='10'", timeout=12000)
        tab(A, "cart")
        check("offline edit reached the other phone", text(A, "#cart", "$29.50"), A.inner_text("#cart"))
        A.click("[data-rm]")
        tab(B, "cart")
        check("removal is shared", text(B, "#cart", "Your cart is empty"))
        A.click("#toast button")
        check("undo is shared", text(B, "#cart", "Growth"))
        with B.expect_download() as d:
            B.click("[data-part]")
        check("ISBN file downloads", Path(d.value.path()).read_text().strip() == ISBN)
        n = len(claude.calls)
        claude.wait = .3
        tab(A, "shelf")
        A.set_input_files("#shelfFile", [cover("", 6)])
        A.wait_for_function("()=>document.querySelector('#scanSt').innerText.includes('1 book read')")
        A.click("#stop")
        check("stop keeps what was read", text(A, "#scanSt", "Stopped. The books read so far were kept."), A.inner_text("#scanSt"))
        time.sleep(1)
        check("a stopped photo still counts", len(claude.calls) == n + 1 and web.Budget(tmp + "/data", 10).spent() > .1)
        check("no page errors", not errs, errs)
        if a.shots:
            B.screenshot(path=f"{a.shots}/web_cart.png")
        b.close()
        srv.should_exit = True
        time.sleep(.5)
    print(f"{len(bad)} failed" if bad else "all passed")
    raise SystemExit(bool(bad))


if __name__ == "__main__":
    main()
