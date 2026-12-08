"""The API server can also serve the built web app (one-process launchers)."""

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from tests.conftest import make_settings


@pytest.fixture
def web(tmp_path):
    out = tmp_path / "out"
    (out / "employees").mkdir(parents=True)
    (out / "index.html").write_text("<h1>home</h1>", encoding="utf-8")
    (out / "employees" / "index.html").write_text("<h1>employees</h1>", encoding="utf-8")
    (out / "404.html").write_text("<h1>missing</h1>", encoding="utf-8")
    return TestClient(create_app(make_settings(tmp_path, frontend_dir=str(out))))


def test_pages_served(web):
    assert "home" in web.get("/").text
    r = web.get("/employees/?id=abc")
    assert r.status_code == 200 and "employees" in r.text


def test_unknown_page_gets_404_page(web):
    r = web.get("/no-such-page/")
    assert r.status_code == 404 and "missing" in r.text


def test_api_still_json(web):
    assert web.get("/api/health").json()["status"] == "ok"
    r = web.get("/api/v1/no-such-endpoint")
    assert r.status_code == 404 and r.headers["content-type"].startswith("application/json")


def test_missing_build_is_a_clear_error(tmp_path):
    with pytest.raises(RuntimeError, match="build the web app"):
        create_app(make_settings(tmp_path, frontend_dir=str(tmp_path / "nowhere")))
