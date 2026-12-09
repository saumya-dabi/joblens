"""Screenshot every screen of each prototype at 1440 and 390, plus overflow and axe checks."""
import json, sys, pathlib
from playwright.sync_api import sync_playwright
from axe_playwright_python.sync_playwright import Axe
here = pathlib.Path(__file__).parent; out = here / "shots"; out.mkdir(exist_ok=True)
files = ["a-marked.html", "b-strip.html", "c-loupe.html"]; screens = ["landing", "feed", "report", "apps"]
report = {}
OVER = "() => {const W=document.documentElement.clientWidth;const b=[];for(const e of document.querySelectorAll('body *')){const r=e.getBoundingClientRect();if(r.width&&r.right>W+1&&!e.closest('.chips,.board,.nav,.scroll,.filters,.bar'))b.push(e.tagName+'.'+e.className)};return b.slice(0,6)}"
with sync_playwright() as p:
    br = p.chromium.launch(args=["--no-sandbox", "--disable-gpu"])
    for f in files:
        for w, h in ((1440, 900), (390, 844)):
            pg = br.new_page(viewport={"width": w, "height": h}, device_scale_factor=1)
            pg.emulate_media(reduced_motion="reduce")
            pg.goto((here / f).as_uri()); pg.wait_for_load_state("networkidle"); pg.wait_for_timeout(800)
            for s in screens:
                pg.locator(f"#{s}").screenshot(path=str(out / f"{f[:-5]}-{s}-{w}.png"), animations="disabled", timeout=90000)
            key = f"{f}@{w}"; report[key] = {"overflow": pg.evaluate(OVER)}
            if w == 1440:
                r = Axe().run(pg); v = r.response["violations"]
                report[key]["axe"] = [(x["id"], x["impact"], len(x["nodes"])) for x in v]
            pg.close()
    br.close()
(here / "checks.json").write_text(json.dumps(report, indent=1)); print(json.dumps(report, indent=1))
