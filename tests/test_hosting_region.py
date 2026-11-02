"""JOBLENS_HOSTING_REGION (Plan B, B11): the privacy copy says where data lives. `oracle-india` (default, the Oracle VM)
until the cutover, `aws-mumbai` on EC2 (pushed by envpush). Templates read it as `hosting_region`."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from joblens.config import Settings
from joblens.main import create_app

ORACLE_COPY = "Oracle Cloud"
AWS_COPY = "Amazon Web Services"


def _privacy(tmp_path, **env) -> str:
    s = Settings(PUBLIC_BASE_URL="https://getjoblens.vercel.app", JOBLENS_DB_PATH=tmp_path / "t.db", **env)
    with TestClient(create_app(s)) as c:
        r = c.get("/privacy")
    assert r.status_code == 200
    return r.text


def test_default_is_oracle_india(monkeypatch):
    monkeypatch.delenv("JOBLENS_HOSTING_REGION", raising=False)
    assert Settings().hosting_region == "oracle-india"


@pytest.mark.parametrize("raw", ["", "  "])
def test_blank_is_the_default(monkeypatch, raw):
    monkeypatch.setenv("JOBLENS_HOSTING_REGION", raw)
    assert Settings().hosting_region == "oracle-india"


def test_env_selects_aws_mumbai(monkeypatch):
    monkeypatch.setenv("JOBLENS_HOSTING_REGION", "aws-mumbai")
    assert Settings().hosting_region == "aws-mumbai"


def test_unknown_region_is_refused(monkeypatch):
    monkeypatch.setenv("JOBLENS_HOSTING_REGION", "aws-frankfurt")
    with pytest.raises(ValidationError):
        Settings()


def test_privacy_oracle_india_variant(tmp_path):
    html = _privacy(tmp_path)
    assert "Where your data is stored" in html
    assert f"a server we run on {ORACLE_COPY} in Mumbai, India" in html
    assert "Cloudflare" in html
    assert AWS_COPY not in html and "CloudFront" not in html


def test_privacy_aws_mumbai_variant(tmp_path):
    html = _privacy(tmp_path, JOBLENS_HOSTING_REGION="aws-mumbai")
    assert "Where your data is stored" in html
    assert f"a server we run on {AWS_COPY} (AWS) in Mumbai, India" in html
    assert "Amazon CloudFront" in html
    assert ORACLE_COPY not in html and "Cloudflare" not in html


def test_every_template_sees_hosting_region(tmp_path):
    """`hosting_region` is in the base render context (the /account page on the wave5 branch reads it)."""
    from joblens.web import router

    seen = {}
    real = router.templates.TemplateResponse

    def spy(request, name, ctx, status_code=200):
        seen[name] = ctx.get("hosting_region")
        return real(request, name, ctx, status_code=status_code)

    s = Settings(
        PUBLIC_BASE_URL="https://getjoblens.vercel.app",
        JOBLENS_DB_PATH=tmp_path / "t.db",
        JOBLENS_HOSTING_REGION="aws-mumbai",
    )
    with TestClient(create_app(s)) as c:
        router.templates.TemplateResponse = spy
        try:
            for path in ("/", "/terms", "/connect"):
                assert c.get(path).status_code == 200
        finally:
            router.templates.TemplateResponse = real
    assert seen and set(seen.values()) == {"aws-mumbai"}


def test_conftest_clears_a_shell_export(monkeypatch):
    """tests/conftest.py ISOLATED_ENV holds the flag, so a developer shell's value never reaches a test."""
    from tests.conftest import ISOLATED_ENV

    assert "JOBLENS_HOSTING_REGION" in ISOLATED_ENV
