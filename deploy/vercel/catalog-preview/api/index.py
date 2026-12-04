"""Catalog preview on Vercel (DR-032): the feed's ranking served by one Python function from the slim catalog.

Not the product. No sign-in, no saved jobs, no resume upload: a query form and a JSON endpoint that run the same
`feed.rank_all` as the app, with stage 1 and the row fetch on Postgres + Turso instead of SQLite. Its job is to show
the catalog path works on serverless at $0, and how fast. Built into a deploy folder by ../build.sh.

GET /                -> query form
GET /api/feed        -> ranked jobs, JSON (titles, skills, cities, countries, remote, limit)
GET /api/health      -> catalog size and last sync
"""

from __future__ import annotations

import os
import shutil
import threading
import time
from pathlib import Path

os.environ.setdefault("JOBLENS_CATALOG", "pg")
os.environ.setdefault("JOBLENS_LLM_ENABLED", "0")

from fastapi import FastAPI, Query  # noqa: E402
from fastapi.responses import HTMLResponse, JSONResponse  # noqa: E402

from joblens.catalog import backend as cat  # noqa: E402
from joblens.match import embed as embed_mod  # noqa: E402
from joblens.match import feed  # noqa: E402
from joblens.profile.models import Preferences, Profile  # noqa: E402

BUNDLED_MODELS = Path(__file__).resolve().parent.parent / "models"
TMP_MODELS = Path("/tmp/joblens-models")
_MODEL_LOCK = threading.Lock()

app = FastAPI(title="JobLens catalog preview", docs_url=None, redoc_url=None, openapi_url=None)


def _models_ready() -> None:
    """The function's filesystem is read-only except /tmp, and fastembed may write next to the model: copy once."""
    with _MODEL_LOCK:
        if not (TMP_MODELS / ".ready").exists():
            shutil.copytree(BUNDLED_MODELS, TMP_MODELS, dirs_exist_ok=True)
            (TMP_MODELS / ".ready").touch()
        embed_mod.MODELS_DIR = TMP_MODELS


def _split(v: str | None) -> list[str]:
    return [x.strip() for x in (v or "").split(",") if x.strip()][:10]


def _rank(profile: Profile, prefs: Preferences, timing: dict) -> list:
    try:
        return feed.rank_all(None, profile, prefs, catalog=cat.get_backend(), timing=timing)
    except Exception as e:  # a pooled connection the pooler closed while the instance idled: reconnect once
        if type(e).__module__.split(".")[0] != "psycopg":
            raise
        cat._BACKEND = None
        return feed.rank_all(None, profile, prefs, catalog=cat.get_backend(), timing=timing)


@app.get("/api/feed")
def api_feed(
    titles: str = Query("", description="comma-separated target titles"),
    skills: str = Query("", description="comma-separated skills"),
    cities: str = Query("", description="comma-separated cities"),
    countries: str = Query("", description="comma-separated ISO country codes"),
    remote: bool = True,
    limit: int = Query(20, ge=1, le=50),
) -> JSONResponse:
    t0 = time.perf_counter()
    _models_ready()
    tl = _split(titles)
    if not tl:
        return JSONResponse({"error": "give at least one title"}, status_code=422)
    profile = Profile(titles=tl, skills=_split(skills), locations=_split(cities))
    prefs = Preferences(
        target_titles=tl,
        locations=_split(cities),
        countries=[c.upper() for c in _split(countries)],
        remote_ok=remote,
    )
    timing: dict = {}
    items = _rank(profile, prefs, timing)[:limit]
    timing["request_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    keep = (
        "job_id",
        "score",
        "title",
        "company_name",
        "location",
        "posted_at",
        "url",
        "workplace",
        "sources",
    )
    return JSONResponse(
        {"timing": timing, "items": [{k: getattr(r, k) for k in keep} for r in items]},
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/health")
def api_health() -> JSONResponse:
    b = cat.get_backend()
    meta = b.pg.execute("SELECT value, updated_at FROM catalog_meta WHERE key = 'last_sync'").fetchone()
    return JSONResponse(
        {
            "catalog_jobs": b.n_jobs(),
            "last_sync": meta[0] if meta else None,
            "synced_at": meta[1].isoformat() if meta else None,
            "region": os.environ.get("VERCEL_REGION"),
        }
    )


PAGE = r"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<meta name="robots" content="noindex"><title>JobLens catalog preview</title>
<style>body{font:15px/1.5 system-ui,sans-serif;max-width:860px;margin:2rem auto;padding:0 1rem;color:#1f2328}
input{font:inherit;padding:.35rem .5rem;width:100%;box-sizing:border-box}label{display:block;margin:.5rem 0 .15rem}
button{font:inherit;padding:.45rem 1rem;margin-top:.8rem}li{margin:.5rem 0}small{color:#59636e}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:0 1rem}pre{background:#f6f8fa;padding:.6rem;overflow:auto}</style></head>
<body><h1>JobLens catalog preview</h1><p><small>Preview of the serverless catalog path (DR-032). Not the product: no
sign-in, no saved data. Same ranking code as joblens.club, running on Vercel with Supabase Postgres and Turso.</small></p>
<form id="f"><div class="grid">
<div><label>Target titles (comma-separated)</label><input name="titles" value="Data Analyst" required></div>
<div><label>Skills</label><input name="skills" value="SQL, Python, Tableau"></div>
<div><label>Cities</label><input name="cities" value="Bengaluru"></div>
<div><label>Countries (ISO codes)</label><input name="countries" value="IN"></div></div>
<label><input type="checkbox" name="remote" checked style="width:auto"> Remote is fine</label>
<button>Rank jobs</button></form><p id="t"></p><ol id="r"></ol>
<script>
const f=document.getElementById('f');
f.onsubmit=async e=>{e.preventDefault();const p=new URLSearchParams(new FormData(f));p.set('remote',f.remote.checked);
document.getElementById('t').textContent='Ranking...';const t0=performance.now();
const r=await fetch('/api/feed?'+p);const j=await r.json();
if(!r.ok){document.getElementById('t').textContent=j.error||('HTTP '+r.status);return}
const ms=Math.round(performance.now()-t0);const tm=j.timing;
document.getElementById('t').innerHTML='<small>'+j.items.length+' jobs, '+ms+' ms in the browser; server '+tm.request_ms+
' ms (embed '+tm.embed_ms+', keyword '+tm.bm25_ms+', vector '+tm.dense_ms+', exact sims '+tm.vectors_ms+', fetch '+tm.fetch_ms+
', score '+tm.score_ms+'), '+tm.candidates+' candidates</small>';
const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const safe=u=>/^https?:\/\//i.test(u||'')?u:'#';
document.getElementById('r').innerHTML=j.items.map(x=>'<li><a href="'+esc(safe(x.url))+'" rel="noopener nofollow" target="_blank">'+
esc(x.title)+'</a> - '+esc(x.company_name)+' <small>'+esc(x.location)+' &middot; score '+x.score.toFixed(1)+'</small></li>').join('')};
</script></body></html>"""


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    return HTMLResponse(PAGE, headers={"X-Robots-Tag": "noindex"})
