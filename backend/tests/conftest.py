"""Integration tests use a dedicated, disposable MySQL schema, never a production DB."""

import os

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url

from backend.app import create_app
from backend.config import Settings
from backend.models import Base


@pytest.fixture(scope="session")
def test_url():
    value = os.getenv("LINKFLOW_TEST_DATABASE_URL", "")
    if not value:
        pytest.skip("Set LINKFLOW_TEST_DATABASE_URL to a dedicated MySQL database ending in _test")
    url = make_url(value)
    if not url.drivername.startswith("mysql") or not url.database or not url.database.endswith("_test"):
        raise RuntimeError("Tests only permit MySQL schemas ending in _test")
    return value


@pytest.fixture
def app(test_url, tmp_path):
    engine = create_engine(test_url)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    settings = Settings(
        database_url=test_url,
        public_base_url="http://testserver",
        allowed_hosts="testserver",
        admin_password="Test-password-2026",
        app_secret="test-secret-" + "x" * 40,
        data_dir=str(tmp_path),
        development=True,
        trusted_proxy_cidrs="",
    )
    app = create_app(settings)
    yield app
    app.state.engine.dispose()
    Base.metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture
def client(app):
    with TestClient(app, base_url="http://testserver", follow_redirects=False) as client:
        response = client.post(
            "/api/v1/auth/login", json={"username": "admin", "password": "Test-password-2026"}
        )
        assert response.status_code == 200, response.text
        client.headers["x-csrf-token"] = response.json()["csrf_token"]
        yield client


def make_link(client, **kwargs):
    response = client.post(
        "/api/v1/links", json={"title": "测试链接", "target_url": "https://example.com/first", **kwargs}
    )
    assert response.status_code == 201, response.text
    return response.json()


def edit_payload(link, **kwargs):
    fields = (
        "title",
        "target_url",
        "note",
        "redirect_type",
        "enabled",
        "starts_at",
        "expires_at",
        "max_visits",
    )
    return {**{key: link[key] for key in fields}, **kwargs}
