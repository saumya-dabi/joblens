def test_healthz_ok(client):
    r = client.get("/healthz")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["schema"] >= 1
    assert body["open_jobs"] == 0
    assert r.headers["cache-control"] == "no-store"


def test_no_slash_redirect_leaks_host(client):
    # Behind the proxy a slash redirect would point at the tunnel host (S4); it must 404 instead.
    r = client.get("/healthz/", follow_redirects=False)
    assert r.status_code == 404


def test_index_uses_public_base_url(client):
    r = client.get("/", headers={"host": "random.trycloudflare.com"})
    assert "https://getjoblens.vercel.app/healthz" in r.text
    assert "trycloudflare" not in r.text


def test_client_ip_from_vercel_header():
    from starlette.requests import Request

    from joblens.main import client_ip

    scope = {
        "type": "http",
        "headers": [(b"x-vercel-forwarded-for", b"203.0.113.7"), (b"x-forwarded-for", b"10.0.0.1")],
        "client": ("127.0.0.1", 1),
    }
    assert client_ip(Request(scope)) == "203.0.113.7"
