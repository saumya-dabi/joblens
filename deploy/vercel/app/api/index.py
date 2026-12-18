"""JobLens on Vercel (DR-033): the real FastAPI app as one Python function.

Public jobs come from the served catalog (Postgres `cjobs` + Turso `jvec`/`jdesc`, DR-032); people's data from the
Turso user database (JOBLENS_DB_PATH=libsql://..., joblens.dbx). No background workers: fit reports and deep checks
run one bounded step per tick request (JOBLENS_BACKGROUND=steps, joblens.jobsteps, DR-034), collection runs on GitHub
Actions, email alerts are off, the ranking warm-up and the start-up migration pass are off (migrations run once at
deploy). Built into a deploy folder by ../build.sh.
"""

from __future__ import annotations

import os
import shutil
import threading
from pathlib import Path

os.environ.setdefault("JOBLENS_CATALOG", "pg")
os.environ.setdefault("JOBLENS_WARMUP", "0")
os.environ.setdefault("JOBLENS_MIGRATE_ON_START", "0")
os.environ.setdefault("JOBLENS_ALERTS_INBOX", "0")
os.environ.setdefault("JOBLENS_LOG_JSON", "1")
os.environ.setdefault("JOBLENS_BACKGROUND", "steps")  # DR-034: no thread outlives its request here
os.environ.setdefault("JOBLENS_ANALYTICS_FLUSH", "1")  # DR-049: send events before the function freezes
os.environ.setdefault("JOBLENS_SAMPLE_CACHE_DB", "1")  # DR-050: the sample ranking shared by every instance
os.environ.setdefault("JOBLENS_HOSTING_REGION", "vercel-turso")  # what /privacy and /account say (DR-033)

BUNDLED_MODELS = Path(__file__).resolve().parent.parent / "models"
TMP_MODELS = Path("/tmp/joblens-models")
_LOCK = threading.Lock()


def _models_ready() -> None:
    """The function's filesystem is read-only except /tmp, and fastembed may write next to the model: copy once."""
    with _LOCK:
        if BUNDLED_MODELS.exists() and not (TMP_MODELS / ".ready").exists():
            shutil.copytree(BUNDLED_MODELS, TMP_MODELS, dirs_exist_ok=True)
            (TMP_MODELS / ".ready").touch()
    os.environ.setdefault("JOBLENS_MODELS_DIR", str(TMP_MODELS))


_models_ready()

from joblens.main import create_app  # noqa: E402
from joblens.match import embed as embed_mod  # noqa: E402

embed_mod.MODELS_DIR = TMP_MODELS
app = create_app()
app.state.startup()  # the runtime may not send ASGI lifespan events; startup() is idempotent
