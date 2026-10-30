"""Profile API: upload -> rules profile -> background LLM merge (fake LLM) -> hybrid; caps, types, preferences,
delete-my-data, sessions and retention."""

from __future__ import annotations

import hashlib
import io
import json
from datetime import timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from joblens import llm as llm_mod
from joblens.config import Settings
from joblens.db import connect
from joblens.llm import LLMClient
from joblens.main import create_app
from joblens.profile.api import get_llm_client
from joblens.profile.retention import purge_expired
from joblens.profile.store import now_utc, ts

RESUME = """FICTIONAL — synthetic test resume. Not a real person.
Sam Example
Austin, TX | sam.example@example.com | github.com/sam-example

EXPERIENCE
Senior Data Engineer, Example Analytics, Austin, TX, Jan 2021 – Present
- Built Spark and Airflow pipelines on AWS; dbt models in Snowflake. Unique bullet: zebra-quokka-777.
Data Engineer, Sample Corp, Jun 2017 – Dec 2020
- Python ETL into PostgreSQL.

SKILLS
Python, SQL, Spark, Airflow, dbt, Snowflake, AWS, PostgreSQL

EDUCATION
B.S. Computer Science, Example State University, 2017
"""

LLM_ANSWER = {
    "titles": ["Senior Data Engineer", "Data Engineer"],
    "total_years_experience": 9.2,
    "seniority": "senior",
    "skills": ["Python", "Apache Spark", "Airflow", "Kafka"],  # Kafka is not in the resume: guard drops it
    "industries": ["Data & Analytics"],
    "education": [{"degree": "B.S. Computer Science", "institution": "Example State University"}],
    "locations": ["Austin, TX, USA"],
    "links": [],
    "email": "sam.example@example.com",
    "summary": "Data engineer with nine years of pipeline work.",
}


class FakeLLM:
    def __init__(self, status: int = 200):
        self.status = status
        self.calls = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls += 1
        if self.status != 200:
            return httpx.Response(self.status)
        text = json.dumps(LLM_ANSWER)
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": text}]}}]})


@pytest.fixture(autouse=True)
def _reset():
    llm_mod.reset_cooldowns()


def make_client(tmp_path, fake: FakeLLM | None = None, **settings_kw):
    settings = Settings(
        PUBLIC_BASE_URL="https://getjoblens.vercel.app", JOBLENS_DB_PATH=tmp_path / "api.db", **settings_kw
    )
    app = create_app(settings)
    fake = fake or FakeLLM()
    app.dependency_overrides[get_llm_client] = lambda: LLMClient(
        "gemini:fake-model",
        enabled=settings.llm_enabled,
        keys={"gemini": "k"},
        transport=httpx.MockTransport(fake),
    )
    return TestClient(app, base_url="https://testserver"), fake


def upload(client, data: bytes = RESUME.encode(), name="resume.txt", ctype="text/plain", **fields):
    return client.post("/api/profile", files={"file": (name, data, ctype)}, data=fields or None)


def db_rows(tmp_path, sql, args=()):
    c = connect(tmp_path / "api.db")
    try:
        return [dict(r) for r in c.execute(sql, args)]
    finally:
        c.close()


def test_upload_rules_then_background_hybrid(tmp_path):
    client, fake = make_client(tmp_path)
    with client:
        r = upload(client)
        assert r.status_code == 201, r.text
        body = r.json()
        assert body["status"] == "rules" and body["llm"] == "pending"
        assert body["profile"]["titles"][0] == "Senior Data Engineer"
        assert body["profile"]["email"] == "sam.example@example.com"
        assert body["preferences"]["target_titles"] == ["Senior Data Engineer", "Data Engineer"]
        assert r.headers["cache-control"] == "no-store"

        cookie = r.headers["set-cookie"]
        assert "jl_sid=" in cookie and "HttpOnly" in cookie and "Secure" in cookie
        assert "samesite=lax" in cookie.lower() and "Path=/" in cookie and "Domain" not in cookie
        assert "Max-Age=86400" in cookie

        g = client.get(body["poll"])  # the background merge ran after the response was sent
        assert g.status_code == 200
        merged = g.json()
        assert merged["status"] == "hybrid" and merged["llm"] == "done"
        assert merged["profile"]["industries"] == ["Data & Analytics"]
        skills = {s.lower() for s in merged["profile"]["skills"]}
        assert {"python", "airflow", "snowflake", "dbt"} <= skills
        assert "kafka" not in skills  # fabrication guard
        assert merged["profile"]["links"] == ["github.com/sam-example"]  # links from regexes
        assert fake.calls == 1

    token = client.cookies.get("jl_sid")
    sessions = db_rows(tmp_path, "SELECT id, expires_at FROM sessions")
    assert len(sessions) == 1 and sessions[0]["id"] == hashlib.sha256(token.encode()).hexdigest()
    assert token not in json.dumps(sessions)
    # DR-013: the extracted text is kept only in profiles.resume_text (for the Stage 3 rerank), nowhere else
    assert "zebra-quokka" in db_rows(tmp_path, "SELECT resume_text FROM profiles")[0]["resume_text"]
    prof = db_rows(tmp_path, "SELECT * FROM profiles")[0]
    prof.pop("resume_text")
    assert "zebra-quokka" not in json.dumps(prof)
    for table in ("sessions", "llm_cache"):
        assert "zebra-quokka" not in json.dumps(db_rows(tmp_path, f"SELECT * FROM {table}"))
    row = db_rows(tmp_path, "SELECT resume_sha256, parser FROM profiles")[0]
    assert row["resume_sha256"] == hashlib.sha256(RESUME.encode()).hexdigest() and row["parser"] == "hybrid"


def test_upload_formats_pdf_and_docx(tmp_path):
    import docx
    from fpdf import FPDF

    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=10)
    for ln in RESUME.replace("—", "-").replace("–", "-").splitlines():
        pdf.multi_cell(0, 5, ln or " ", new_x="LMARGIN", new_y="NEXT")
    d = docx.Document()
    for ln in RESUME.splitlines():
        d.add_paragraph(ln)
    buf = io.BytesIO()
    d.save(buf)
    client, _ = make_client(tmp_path, JOBLENS_LLM_ENABLED=False)
    with client:
        for data, name in ((bytes(pdf.output()), "cv.pdf"), (buf.getvalue(), "cv.docx")):
            r = upload(client, data, name, "application/octet-stream")
            assert r.status_code == 201, r.text
            assert r.json()["profile"]["titles"][0] == "Senior Data Engineer"
            assert r.json()["llm"] == "disabled"


def test_size_cap_413(tmp_path):
    client, _ = make_client(tmp_path)
    with client:
        r = upload(client, b"a" * (5 * 1024 * 1024 + 10))
        assert r.status_code == 413
        r = client.post(
            "/api/profile",
            content=b"x" * (6 * 1024 * 1024),
            headers={"content-type": "multipart/form-data; boundary=zzz"},
        )
        assert r.status_code == 413
    assert db_rows(tmp_path, "SELECT * FROM profiles") == []


def test_wrong_type_415_and_scan_422(tmp_path):
    from fpdf import FPDF
    from PIL import Image

    client, _ = make_client(tmp_path)
    with client:
        assert upload(client, b"\x89PNG\r\n\x1a\n" + b"\x00" * 500, "cv.png", "image/png").status_code == 415
        assert (
            upload(client, b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 500, "cv.doc").status_code == 415
        )
        assert (
            client.post(
                "/api/profile", content=RESUME.encode(), headers={"content-type": "text/plain"}
            ).status_code
            == 415
        )
        img = io.BytesIO()
        Image.new("RGB", (200, 300), "white").save(img, format="PNG")
        pdf = FPDF()
        pdf.add_page()
        pdf.image(io.BytesIO(img.getvalue()), x=10, y=10, w=100)
        r = upload(client, bytes(pdf.output()), "scan.pdf", "application/pdf")
        assert r.status_code == 422 and "scan" in r.json()["detail"].lower()
        assert client.post("/api/profile", files={"other": ("a.txt", b"x")}).status_code == 400


def test_use_llm_opt_out_and_kill_switch(tmp_path):
    client, fake = make_client(tmp_path)
    with client:
        r = upload(client, use_llm="0")
        assert r.json()["llm"] == "disabled"
        assert client.get(r.json()["poll"]).json()["status"] == "rules"
    assert fake.calls == 0
    client2, fake2 = make_client(tmp_path / "b", JOBLENS_LLM_ENABLED=False)
    with client2:
        assert upload(client2).json()["llm"] == "disabled"
    assert fake2.calls == 0


def test_llm_failure_keeps_rules_profile(tmp_path):
    client, fake = make_client(tmp_path, FakeLLM(status=500))
    with client:
        r = upload(client)
        g = client.get(r.json()["poll"]).json()
        assert g["status"] == "rules" and g["llm"] == "failed"
        assert g["profile"] == r.json()["profile"]


def test_preferences_update_and_validation(tmp_path):
    client, _ = make_client(tmp_path)
    with client:
        pid = upload(client).json()["profile_id"]
        prefs = {
            "target_titles": ["Staff Data Engineer"],
            "locations": ["Remote"],
            "remote_ok": True,
            "countries": ["US", "ca"],
            "seniority": ["senior", "lead"],
            "salary_floor": 180000,
            "salary_currency": "usd",
            "job_types": ["full_time", "contract"],
            "industries": ["Fintech"],
            "dealbreakers": ["crypto", "on-call 24/7"],
            "work_authorization": ["US"],
        }
        r = client.put(f"/api/profile/{pid}/preferences", json=prefs)
        assert r.status_code == 200, r.text
        assert r.json()["preferences"]["countries"] == ["US", "CA"]
        assert r.json()["preferences"]["salary_currency"] == "USD"
        assert client.get(f"/api/profile/{pid}").json()["preferences"]["dealbreakers"] == [
            "crypto",
            "on-call 24/7",
        ]
        for bad in ({"salary_floor": 5}, {"countries": ["Narnia"]}, {"seniority": ["boss"]}, {"x": 1}):
            assert client.put(f"/api/profile/{pid}/preferences", json=bad).status_code == 422
        assert client.put("/api/profile/99999/preferences", json={}).status_code == 404


def test_session_checks(tmp_path):
    client, _ = make_client(tmp_path)
    with client:
        pid = upload(client).json()["profile_id"]
        assert client.get(f"/api/profile/{pid}").status_code == 200
        other, _ = make_client(tmp_path)  # same DB, no cookie
        with other:
            assert other.get(f"/api/profile/{pid}").status_code == 401
            upload(other)  # a different guest session
            assert other.get(f"/api/profile/{pid}").status_code == 404
        # re-upload in the same session replaces the profile and keeps the session
        pid2 = upload(client).json()["profile_id"]
        assert client.get(f"/api/profile/{pid}").status_code == 404
        assert client.get(f"/api/profile/{pid2}").status_code == 200


def test_delete_me_removes_everything(tmp_path):
    client, _ = make_client(tmp_path)
    with client:
        pid = upload(client).json()["profile_id"]
        sid = db_rows(tmp_path, "SELECT session_id FROM profiles WHERE id = ?", (pid,))[0]["session_id"]
        c = connect(tmp_path / "api.db")
        job = c.execute(
            "INSERT INTO jobs(fingerprint, title, company_name) VALUES ('fp', 'T', 'C')"
        ).lastrowid
        c.execute("INSERT INTO saved_jobs(session_id, job_id) VALUES (?, ?)", (sid, job))
        c.close()
        assert len(db_rows(tmp_path, "SELECT * FROM llm_cache WHERE kind = 'profile'")) == 1

        r = client.delete("/api/me")
        assert r.status_code == 200
        assert r.json()["deleted"] == {
            "profiles": 1,
            "saved_jobs": 1,
            "sessions": 1,
            "llm_cache": 1,
            "rerank_cache": 0,
            "user_jobs": 0,
            "private_jobs": 0,
            "paired_browsers": 0,
            "sync_runs": 0,
        }
        assert "jl_sid=" in r.headers["set-cookie"]
        assert client.get(f"/api/profile/{pid}").status_code == 401
    for table in ("profiles", "saved_jobs", "sessions", "llm_cache"):
        assert db_rows(tmp_path, f"SELECT * FROM {table}") == [], table
    assert len(db_rows(tmp_path, "SELECT * FROM jobs")) == 1  # public data untouched


def test_retention_purges_guest_data_after_24h(tmp_path):
    client, _ = make_client(tmp_path)
    with client:
        upload(client)
    c = connect(tmp_path / "api.db")
    try:
        assert purge_expired(c)["sessions"] == 0
        later = now_utc() + timedelta(hours=24, minutes=1)
        out = purge_expired(c, now=later)
        assert out == {"sessions": 1, "profiles": 1, "saved_jobs": 0, "llm_cache": 1, "rerank_cache": 0}
        assert c.execute("SELECT COUNT(*) FROM profiles").fetchone()[0] == 0
        # cached LLM parses older than 24 h go even when their session is gone already
        c.execute("INSERT INTO llm_cache(key, model, response, kind) VALUES ('k', 'm', '{}', 'profile')")
        c.execute("UPDATE llm_cache SET created_at = ?", (ts(now_utc() - timedelta(hours=25)),))
        assert purge_expired(c)["llm_cache"] == 1
    finally:
        c.close()


def test_profile_fields_update_and_validation(tmp_path):
    client, _ = make_client(tmp_path, JOBLENS_LLM_ENABLED=False)
    with client:
        pid = upload(client).json()["profile_id"]
        before = client.get(f"/api/profile/{pid}").json()["profile"]
        r = client.put(
            f"/api/profile/{pid}/profile",
            json={"titles": ["Staff Data Engineer", " staff data engineer "], "total_years": 9.5,
                  "seniority": "Lead", "skills": ["Python", "dbt", "python"]},
        )  # fmt: skip
        assert r.status_code == 200, r.text
        prof = r.json()["profile"]
        assert prof["titles"] == ["Staff Data Engineer"] and prof["total_years"] == 9.5
        assert prof["seniority"] == "lead" and prof["skills"] == ["Python", "dbt"]
        assert prof["education"] == before["education"] and prof["email"] == before["email"]  # untouched
        assert client.get(f"/api/profile/{pid}").json()["profile"] == prof
        # partial update: only skills change; an explicit null seniority clears it
        r = client.put(f"/api/profile/{pid}/profile", json={"skills": ["Go"], "seniority": None})
        assert r.json()["profile"]["skills"] == ["Go"] and r.json()["profile"]["seniority"] is None
        assert r.json()["profile"]["titles"] == ["Staff Data Engineer"]
        for bad, field in (({"total_years": 61}, "total_years"), ({"total_years": "lots"}, None),
                           ({"seniority": "boss"}, "seniority"), ({"skills": ["x"] * 81}, "skills"),
                           ({"titles": "x" * 5, "extra": 1}, None)):  # fmt: skip
            b = client.put(f"/api/profile/{pid}/profile", json=bad)
            assert b.status_code == 422, bad
            if field:
                assert field in b.json()["errors"]
        assert client.put("/api/profile/99999/profile", json={}).status_code == 404
        other, _ = make_client(tmp_path)
        with other:
            assert other.put(f"/api/profile/{pid}/profile", json={}).status_code == 401
        # while the background AI merge runs the fields are locked (409), so the merge can't be overwritten
        c = connect(tmp_path / "api.db")
        c.execute("UPDATE profiles SET llm_status = 'pending' WHERE id = ?", (pid,))
        c.close()
        assert client.put(f"/api/profile/{pid}/profile", json={"skills": ["Rust"]}).status_code == 409
        assert client.get(f"/api/profile/{pid}").json()["profile"]["skills"] == ["Go"]
