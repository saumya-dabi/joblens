"""Exercise scorecard_cdp's R7 desktop path (title -> pane -> .pane-open -> /jobs/) with its own Browser/Page, from /demo
(the upload step is unchanged by lane C)."""

import sys

from scripts.scorecard_cdp import Browser, Page

base = sys.argv[1]
for w, h, mobile in ((1440, 900, False), (390, 844, True)):
    br = Browser()
    page = Page(br.port)
    try:
        page.viewport(w, h, mobile)
        page.nav(base + "/demo")
        page.wait("document.querySelector('.job-card .job-title a')", 60)
        page.click(".job-card .job-title a")
        pane = False
        if not mobile:
            page.wait(
                "location.pathname.startsWith('/jobs/') || !!document.querySelector('#job-pane .pane-open')",
                45,
            )
            if not page.eval("location.pathname.startsWith('/jobs/')"):
                pane = True
                page.click("#job-pane .pane-open")
        page.wait("location.pathname.startsWith('/jobs/') && document.readyState === 'complete'", 45)
        print(
            w,
            "pane" if pane else "direct",
            page.eval("location.pathname + location.search"),
            "errors",
            page.errors(),
        )
    finally:
        page.close()
        br.close()
