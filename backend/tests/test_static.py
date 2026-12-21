"""SPA/static serving must never expose files outside the static directory."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from .conftest import Env

INDEX = "<!doctype html><title>Forma</title>"
SECRET = "TOP-SECRET-OUTSIDE-STATIC"


@pytest.fixture
def spa(env: Env) -> Iterator[TestClient]:
    env.static_dir.mkdir(parents=True)
    (env.static_dir / "index.html").write_text(INDEX)
    (env.static_dir / "robots.txt").write_text("User-agent: *\nDisallow: /\n")
    (env.static_dir / "assets").mkdir()
    (env.static_dir / "assets" / "app.js").write_text("console.log(1)")
    (env.static_dir.parent / "secret.txt").write_text(SECRET)
    env.data_dir.mkdir(parents=True)
    (env.data_dir / "leak.txt").write_text(SECRET)

    from app.main import create_app

    with TestClient(create_app(), base_url="http://localhost") as c:
        yield c


def test_index_and_top_level_files(spa: TestClient) -> None:
    r = spa.get("/")
    assert r.status_code == 200 and r.text == INDEX
    assert r.headers["cache-control"] == "no-cache"
    assert "default-src 'self'" in r.headers["content-security-policy"]
    r = spa.get("/robots.txt")
    assert r.status_code == 200 and "Disallow" in r.text


def test_client_side_routes_get_shell(spa: TestClient) -> None:
    for path in ("/dashboard", "/training/abc", "/settings/privacy"):
        r = spa.get(path)
        assert r.status_code == 200 and r.text == INDEX


def test_assets_are_immutable(spa: TestClient) -> None:
    r = spa.get("/assets/app.js")
    assert r.status_code == 200
    assert "immutable" in r.headers["cache-control"]
    assert spa.get("/assets/missing.js").status_code == 404


@pytest.mark.parametrize(
    "path",
    [
        "/../secret.txt",
        "/..%2fsecret.txt",
        "/%2e%2e/secret.txt",
        "/%2e%2e%2fsecret.txt",
        "/..%5csecret.txt",
        "/....//secret.txt",
        "/assets/../../secret.txt",
        "/assets/..%2f..%2fsecret.txt",
        "/assets/%2e%2e/%2e%2e/secret.txt",
        "/assets/%2e%2e%2f%2e%2e%2fsecret.txt",
        "/assets/..%2f..%2fdata%2fleak.txt",
        "/%2fetc%2fpasswd",
        "//etc/passwd",
        "/static/../../secret.txt",
        "/secret.txt",
        "/..",
        "/.",
        "/%00",
    ],
)
def test_path_traversal_never_leaks(spa: TestClient, path: str) -> None:
    r = spa.get(path)
    assert SECRET not in r.text
    assert "root:" not in r.text
    assert r.status_code in (200, 400, 404)
    if r.status_code == 200:
        assert r.text == INDEX


def test_api_paths_are_not_shadowed_by_spa(spa: TestClient) -> None:
    assert spa.get("/api/unknown").status_code == 404
    assert spa.get("/api/dashboard").status_code == 401
    assert spa.get("/healthz").json() == {"status": "ok"}


def test_host_validation(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FORMA_ALLOWED_HOSTS", "forma.local, 192.168.1.10")
    from app.main import create_app

    with TestClient(create_app(), base_url="http://forma.local:8080") as c:
        assert c.get("/api/auth/state").status_code == 200
        assert c.get("/api/auth/state", headers={"host": "evil.example"}).status_code == 400
        assert c.get("/api/auth/state", headers={"host": "localhost"}).status_code == 400
        assert c.get("/api/auth/state", headers={"host": "192.168.1.10:8080"}).status_code == 200
        assert c.get("/healthz", headers={"host": "127.0.0.1:8080"}).status_code == 200


def test_default_host_policy_blocks_public_names(env: Env) -> None:
    # Without FORMA_ALLOWED_HOSTS only IPs, localhost and private suffixes pass (DNS rebinding).
    from app.main import create_app

    with TestClient(create_app(), base_url="http://localhost") as c:
        for host in ("localhost:8080", "192.168.1.10", "[fd00::1]:8080", "zimaos.local", "nas.lan", "box.home.arpa"):
            assert c.get("/api/auth/state", headers={"host": host}).status_code == 200, host
        for host in ("evil.example", "attacker.com:8080", "local.evil.com"):
            assert c.get("/api/auth/state", headers={"host": host}).status_code == 400, host
            assert c.get("/", headers={"host": host}).status_code == 400, host
        # The health check stays reachable on loopback whatever the Host header.
        assert c.get("/healthz", headers={"host": "evil.example"}).status_code == 200
