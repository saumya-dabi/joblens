"""Headless-Chromium walkthrough over raw CDP for scorecard row S7 (no Playwright Python package needed).

walkthrough(base, resume, w, h, mobile) launches the Playwright Chromium on a free port with a fresh profile, then
runs the guest flow on the public URL: landing -> /start upload (the real form + app.js) -> profile -> feed ->
first job's detail page -> Save -> /tracker (the saved job is on the board) -> delete my data (DELETE /api/me from
the page). It records console.error calls, uncaught exceptions and Log-domain errors (failed loads included) and
returns {completed, steps, failed_step, console_errors, ...}. Chromium is killed in a finally block.
"""

from __future__ import annotations

import base64
import contextlib
import itertools
import json
import os
import shutil
import signal
import socket
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any

from websockets.sync.client import connect


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class NoBrowser(RuntimeError):
    """No Chromium or Chrome was found on this machine (the browser tests skip on it)."""


def _chrome() -> str:
    """The browser to drive: $JOBLENS_CHROME, else the newest Playwright Chromium (Linux or macOS cache), else a
    Chromium or Chrome on PATH."""
    named = os.environ.get("JOBLENS_CHROME", "").strip()
    if named:
        if not Path(named).is_file():
            raise NoBrowser(f"JOBLENS_CHROME points at {named}, which is not a file")
        return named
    home = Path.home()
    cands = sorted(home.glob(".cache/ms-playwright/chromium-*/chrome-linux*/chrome"))
    cands += sorted(home.glob("Library/Caches/ms-playwright/chromium-*/chrome-mac*/*.app/Contents/MacOS/*"))
    if cands:
        return str(cands[-1])
    for name in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable"):
        found = shutil.which(name)
        if found:
            return found
    raise NoBrowser("no Chromium found: set JOBLENS_CHROME or install the Playwright Chromium")


class Browser:
    def __init__(self) -> None:
        self.port = _free_port()
        self.profile = tempfile.mkdtemp(prefix="scorecard-chrome-")
        self.proc = subprocess.Popen(
            [
                _chrome(), "--headless=new", "--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage",
                f"--remote-debugging-port={self.port}", "--remote-allow-origins=*", f"--user-data-dir={self.profile}",
                "--no-first-run", "about:blank",
            ],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
        )  # fmt: skip
        end = time.time() + 30
        while time.time() < end:
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{self.port}/json/version", timeout=2)
                return
            except OSError:
                time.sleep(0.3)
        self.close()
        raise RuntimeError("Chromium did not open its debugging port")

    def close(self) -> None:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(self.proc.pid, signal.SIGKILL)
        with contextlib.suppress(Exception):
            self.proc.wait(timeout=10)
        shutil.rmtree(self.profile, ignore_errors=True)


class Page:
    def __init__(self, port: int):
        targets = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=10))
        page = next(t for t in targets if t["type"] == "page")
        self.ws = connect(page["webSocketDebuggerUrl"], max_size=64 * 1024 * 1024, open_timeout=10)
        self.ids = itertools.count(1)
        self.events: list[dict[str, str]] = []
        for m in ("Page.enable", "Runtime.enable", "Log.enable", "Network.enable", "DOM.enable"):
            self.call(m)

    def call(self, method: str, timeout: float = 60, **params: Any) -> dict:
        i = next(self.ids)
        self.ws.send(json.dumps({"id": i, "method": method, "params": params}))
        end = time.time() + timeout
        while True:
            msg = json.loads(self.ws.recv(timeout=max(0.1, end - time.time())))
            if msg.get("id") == i:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result", {})
            if "method" in msg:
                self._event(msg)

    def pump(self, seconds: float = 0.3) -> None:
        end = time.time() + seconds
        while time.time() < end:
            try:
                msg = json.loads(self.ws.recv(timeout=max(0.05, end - time.time())))
            except TimeoutError:
                break
            if "method" in msg:
                self._event(msg)

    def _event(self, msg: dict) -> None:
        m, p = msg["method"], msg.get("params", {})
        if m == "Runtime.consoleAPICalled" and p.get("type") in ("error", "assert"):
            text = " ".join(str(a.get("value", a.get("description", ""))) for a in p.get("args", []))
            self.events.append({"kind": f"console.{p['type']}", "text": text[:400]})
        elif m == "Runtime.exceptionThrown":
            d = p.get("exceptionDetails", {})
            text = d.get("exception", {}).get("description") or d.get("text", "")
            self.events.append({"kind": "exception", "text": text[:400]})
        elif m == "Log.entryAdded":
            e = p.get("entry", {})
            if e.get("level") == "error":
                self.events.append(
                    {
                        "kind": "log.error",
                        "text": f"{e.get('source')}: {e.get('text', '')[:300]} {e.get('url', '')}",
                    }
                )

    def errors(self) -> list[dict[str, str]]:
        return [
            e
            for e in self.events
            if e["kind"] in ("console.error", "console.assert", "exception", "log.error")
        ]

    def viewport(self, w: int, h: int, mobile: bool) -> None:
        self.call(
            "Emulation.setDeviceMetricsOverride", width=w, height=h, deviceScaleFactor=2 if mobile else 1,
            mobile=mobile,
        )  # fmt: skip
        if mobile:
            self.call("Emulation.setTouchEmulationEnabled", enabled=True)

    def eval(self, expr: str) -> Any:
        r = self.call("Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=True)
        if "exceptionDetails" in r:
            raise RuntimeError(str(r["exceptionDetails"].get("exception", {}).get("description"))[:300])
        return r.get("result", {}).get("value")

    def wait(self, expr: str, timeout: float = 30) -> None:
        end = time.time() + timeout
        while time.time() < end:
            with contextlib.suppress(Exception):
                if self.eval(f"!!({expr})"):
                    return
            self.pump(0.25)
        raise TimeoutError(f"waited {timeout:.0f} s for {expr}")

    def nav(self, url: str) -> None:
        self.call("Page.navigate", url=url)
        self.pump(0.3)
        self.wait("document.readyState === 'complete'", 45)
        self.pump(0.5)

    def click(self, selector: str) -> None:
        box = self.eval(
            f"(() => {{ const e = document.querySelector({json.dumps(selector)}); if (!e) return null;"
            " e.scrollIntoView({block: 'center', behavior: 'instant'}); const r = e.getBoundingClientRect();"
            " return [r.left + r.width / 2, r.top + r.height / 2]; })()"
        )
        if not box:
            raise RuntimeError(f"no element {selector}")
        x, y = box
        for t in ("mousePressed", "mouseReleased"):
            self.call("Input.dispatchMouseEvent", type=t, x=x, y=y, button="left", clickCount=1)
        self.pump(0.3)

    def set_file(self, selector: str, path: str) -> None:
        doc = self.call("DOM.getDocument")
        node = self.call("DOM.querySelector", nodeId=doc["root"]["nodeId"], selector=selector)["nodeId"]
        if not node:
            raise RuntimeError(f"no element {selector}")
        self.call("DOM.setFileInputFiles", files=[path], nodeId=node)
        self.eval(
            f"document.querySelector({json.dumps(selector)}).dispatchEvent(new Event('change', {{bubbles: true}}))"
        )

    def shot(self, path: Path) -> None:
        data = self.call("Page.captureScreenshot", format="png")["data"]
        path.write_bytes(base64.b64decode(data))

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self.ws.close()


def walkthrough(base: str, resume: Path, w: int, h: int, mobile: bool, shot: Path | None = None) -> dict:
    """Run the guest flow once; return the steps reached and the console errors seen."""
    steps: list[str] = []
    out: dict[str, Any] = {"viewport": f"{w}x{h}", "steps": steps, "completed": False, "failed_step": None}
    br = Browser()
    page = None
    step = "launch"
    try:
        page = Page(br.port)
        page.viewport(w, h, mobile)
        step = "landing"
        page.nav(base + "/")
        steps.append(step)
        step = "upload"
        page.nav(base + "/start")
        page.wait("document.querySelector('#resume-file')", 20)
        page.set_file("#resume-file", str(resume))
        page.click("#upload-submit")
        page.wait("/^\\/p\\/\\d+$/.test(location.pathname)", 90)
        pid = int(page.eval("location.pathname.split('/')[2]"))
        out["profile_id"] = pid
        steps.append(step)
        step = "feed"
        page.nav(f"{base}/p/{pid}/feed")
        page.wait("document.querySelector('.job-card .job-title a')", 90)
        out["job_cards"] = page.eval("document.querySelectorAll('.job-card').length")
        steps.append(step)
        step = "job_detail"
        page.click(".job-card .job-title a")
        if not mobile:
            # v3 R7: at desktop width the title opens the detail pane beside the list; the real path to the job page
            # is then the pane's "Open the job page" link. Phones: the title still navigates.
            page.wait(
                "location.pathname.startsWith('/jobs/') || !!document.querySelector('#job-pane .pane-open')",
                45,
            )
            if not page.eval("location.pathname.startsWith('/jobs/')"):
                out["pane"] = True
                page.click("#job-pane .pane-open")
        page.wait("location.pathname.startsWith('/jobs/') && document.readyState === 'complete'", 45)
        page.pump(0.5)
        out["job_path"] = page.eval("location.pathname")
        steps.append(step)
        step = "save"
        page.wait("document.querySelector('.save-form button[type=submit]')", 20)
        page.click(".save-form button[type=submit]")
        page.wait("/Saved/.test((document.querySelector('.save-form') || {innerText: ''}).innerText)", 30)
        steps.append(step)
        step = "tracker"
        page.nav(base + "/tracker")
        page.wait("document.querySelector('.tcard')", 30)
        out["tracker_cards"] = page.eval("document.querySelectorAll('.tcard').length")
        steps.append(step)
        if shot:
            with contextlib.suppress(Exception):
                page.shot(shot)
        out["completed"] = True
    except Exception as exc:
        out["failed_step"] = step
        out["error"] = f"{type(exc).__name__}: {exc}"[:300]
    finally:
        if page is not None:
            page.pump(0.5)
            out["console_errors"] = page.errors()
            if out.get("profile_id"):  # clean up the guest's data (session, profile, saved jobs)
                try:
                    out["cleanup"] = page.eval(
                        "fetch('/api/me', {method: 'DELETE'}).then(r => r.ok ? r.json() : {status: r.status})"
                    )
                except Exception as exc:
                    out["cleanup"] = f"failed: {exc}"[:200]
            page.close()
        br.close()
    return out
