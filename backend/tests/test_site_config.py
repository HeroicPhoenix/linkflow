from io import BytesIO
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app, error_page
from backend.config import Settings
from backend.site_config import public_site_config
from deploy import healthcheck


def test_public_footer_without_database(monkeypatch, tmp_path):
    monkeypatch.setenv("ICP_TEXT", "示例ICP备案号")
    monkeypatch.setenv("PSB_TEXT", "示例公网备案号")
    settings = Settings(
        database_url="mysql+pymysql://unused@127.0.0.1:1/unused_test",
        public_base_url="https://links.example.com",
        allowed_hosts="links.example.com",
        admin_password="test-only-password",
        app_secret="s" * 48,
        data_dir=str(tmp_path),
    )
    app = create_app(settings)
    try:
        # No lifespan or MySQL connection: public footer must work independently.
        client = TestClient(app, base_url="https://links.example.com")
        response = client.get("/api/v1/site-config")
        assert response.status_code == 200
        data = response.json()
        assert set(data) == {"icp", "psb"}
        assert data["icp"] == {
            "visible": True,
            "text": "示例ICP备案号",
            "url": "https://beian.miit.gov.cn/",
        }
        assert data["psb"]["visible"] and data["psb"]["text"] == "示例公网备案号"
        assert settings.app_secret not in response.text and "db_password" not in response.text
        assert client.post("/api/v1/site-config").status_code == 405
        # Reproduces the Host rejection before any DB operation can run.
        assert client.get("/api/v1/health", headers={"Host": "127.0.0.1"}).status_code == 400
        assert settings.hosts == ["links.example.com"]
    finally:
        app.state.engine.dispose()


@pytest.mark.parametrize("prefix", ["ICP", "PSB"])
@pytest.mark.parametrize(
    "text,flag,visible", [("备案测试", "true", True), ("备案测试", "false", False), ("", "true", False)]
)
def test_visibility(monkeypatch, prefix, text, flag, visible):
    monkeypatch.setenv(prefix + "_TEXT", text)
    monkeypatch.setenv(prefix + "_FOOTER_VISIBLE", flag)
    assert public_site_config()[prefix.lower()]["visible"] is visible


@pytest.mark.parametrize("prefix", ["ICP", "PSB"])
@pytest.mark.parametrize(
    "suffix,value",
    [
        ("URL", "javascript:alert(1)"),
        ("URL", "http://example.com"),
        ("URL", "https://user:pass@example.com"),
        ("TEXT", "x" * 201),
        ("TEXT", "x\nx"),
        ("FOOTER_VISIBLE", "maybe"),
    ],
)
def test_invalid_registration(monkeypatch, prefix, suffix, value):
    monkeypatch.setenv(prefix + "_" + suffix, value)
    with pytest.raises(ValueError):
        public_site_config()


def test_error_footer_escaped_and_independent_switches(monkeypatch):
    monkeypatch.setenv("ICP_TEXT", '<img src=x onerror="alert(1)">')
    monkeypatch.setenv("PSB_TEXT", "示例公网备案号")
    body = error_page("失效", 410, public_site_config()).body.decode()
    assert "&lt;img" in body and 'src=x onerror="' not in body
    assert "/psb-badge.png" in body and 'rel="noopener noreferrer"' in body
    monkeypatch.setenv("PSB_FOOTER_VISIBLE", "false")
    body = error_page("失效", 410, public_site_config()).body.decode()
    assert "/psb-badge.png" not in body and "&lt;img" in body


@pytest.mark.parametrize(("ready", "path"), [(False, "live"), (True, "health")])
def test_healthcheck_uses_local_url_and_configured_host(monkeypatch, ready, path):
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://links.example.com:8443")
    received = {}

    class Ready(BytesIO):
        status = 200

    def open_request(request, timeout):
        received.update(url=request.full_url, host=request.get_header("Host"), timeout=timeout)
        return Ready(b'{"status":"ok"}')

    monkeypatch.setattr(healthcheck, "build_opener", lambda *args: SimpleNamespace(open=open_request))
    healthcheck.probe(ready=ready)
    assert received == {
        "url": f"http://127.0.0.1:8080/api/v1/{path}",
        "host": "links.example.com:8443",
        "timeout": 15,
    }


def test_healthcheck_rejects_not_ready_and_missing_config(monkeypatch):
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://links.example.com")

    class NotReady(BytesIO):
        status = 200

    monkeypatch.setattr(
        healthcheck,
        "build_opener",
        lambda *args: SimpleNamespace(open=lambda *a, **kw: NotReady(b'{"status":"failed"}')),
    )
    with pytest.raises(ValueError):
        healthcheck.probe()
    monkeypatch.delenv("PUBLIC_BASE_URL")
    with pytest.raises(ValueError):
        healthcheck.probe()
