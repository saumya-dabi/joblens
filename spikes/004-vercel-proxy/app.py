"""Spike 004: FastAPI test origin for the Vercel-rewrite -> Cloudflare-quick-tunnel proxy.

Run: .venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port 8711 --proxy-headers --forwarded-allow-ips='*'
"""
import asyncio
import hashlib
import os
import secrets
import time
from urllib.parse import urlencode

from fastapi import FastAPI, File, Request, UploadFile
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse

PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "https://getjoblens.vercel.app")
app = FastAPI()
SESSIONS: dict[str, str] = {}


def _cookie_kw() -> dict:
    return {"httponly": True, "secure": True, "samesite": "lax", "path": "/"}


@app.get("/echo")
async def echo(request: Request):
    return {
        "method": request.method,
        "path": request.url.path,
        "query": request.url.query,
        "query_params": dict(request.query_params),
        "host": request.headers.get("host"),
        "client_ip": request.client.host if request.client else None,
        "url_seen_by_app": str(request.url),
        "headers": dict(request.headers),
        "cookies": request.cookies,
    }


@app.post("/echo")
async def echo_post(request: Request):
    body = await request.body()
    return {"method": "POST", "len": len(body), "body": body[:200].decode("utf-8", "replace"),
            "content_type": request.headers.get("content-type")}


@app.get("/set-cookie")
async def set_cookie():
    r = JSONResponse({"set": ["sid", "pref"]})
    r.set_cookie("sid", "s-" + secrets.token_hex(8), **_cookie_kw())
    r.set_cookie("pref", "dark", path="/", samesite="lax", secure=True, max_age=3600)
    return r


@app.get("/read-cookie")
async def read_cookie(request: Request):
    return {"cookies": request.cookies}


@app.get("/redirect")
async def redirect_rel():
    return RedirectResponse("/echo?from=redirect", status_code=302)


@app.get("/redirect-abs")
async def redirect_abs():
    return RedirectResponse(f"{PUBLIC_BASE_URL}/echo?from=redirect-abs", status_code=302)


@app.post("/upload")
async def upload(file: UploadFile = File(...)):
    data = await file.read()
    return {"filename": file.filename, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}


@app.get("/auth/start")
async def auth_start():
    state = secrets.token_urlsafe(16)
    qs = urlencode({"state": state, "redirect_uri": f"{PUBLIC_BASE_URL}/auth/callback/fake"})
    r = RedirectResponse(f"/fake-idp/authorize?{qs}", status_code=302)
    r.set_cookie("oauth_state", state, max_age=600, **_cookie_kw())
    return r


@app.get("/fake-idp/authorize")
async def fake_idp(state: str, redirect_uri: str):
    sep = "&" if "?" in redirect_uri else "?"
    return RedirectResponse(f"{redirect_uri}{sep}{urlencode({'code': 'abc', 'state': state})}", status_code=302)


@app.get("/auth/callback/fake")
async def callback(request: Request, code: str, state: str):
    cookie_state = request.cookies.get("oauth_state")
    if not cookie_state or cookie_state != state:
        return JSONResponse({"error": "state mismatch", "cookie": bool(cookie_state)}, status_code=400)
    sid = secrets.token_hex(12)
    SESSIONS[sid] = f"user-for-code-{code}"
    r = RedirectResponse("/me", status_code=302)
    r.delete_cookie("oauth_state", path="/")
    r.set_cookie("session", sid, max_age=3600, **_cookie_kw())
    return r


@app.get("/me")
async def me(request: Request):
    sid = request.cookies.get("session")
    return {"logged_in": sid in SESSIONS, "user": SESSIONS.get(sid)}


@app.get("/sse")
async def sse(n: int = 5, gap: float = 1.0):
    async def gen():
        t0 = time.time()
        for i in range(n):
            yield f"data: tick {i} t={time.time()-t0:.2f}\n\n"
            await asyncio.sleep(gap)
    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/stream")
async def stream(n: int = 4, gap: float = 1.0, pad: int = 0, ct: str = "text/plain"):
    """Diagnose buffering: configurable content-type and per-chunk padding."""
    async def gen():
        t0 = time.time()
        for i in range(n):
            yield f"chunk {i} t={time.time()-t0:.2f} {'x' * pad}\n"
            await asyncio.sleep(gap)
    return StreamingResponse(gen(), media_type=ct, headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"})


@app.get("/slow")
async def slow(s: float = 20):
    await asyncio.sleep(s)
    return {"slept": s}


# CORS for the "browser uploads directly to the tunnel" fallback test.
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
app.add_middleware(CORSMiddleware, allow_origins=[PUBLIC_BASE_URL], allow_credentials=True,
                   allow_methods=["*"], allow_headers=["*"])
