import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from io import BytesIO

import pytest
import zxingcpp
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from sqlalchemy import func, select

from backend.models import Link, Session, Visit, now
from backend.tests.conftest import edit_payload, make_link


def test_modify_preserves_address_and_qr(client):
    link = make_link(client, code="permanent")
    qr = client.get(f"/api/v1/qrcodes/{link['default_qr_id']}").json()
    before = client.get(f"/api/v1/qrcodes/{qr['id']}/image").content
    response = client.get("/s/permanent")
    assert response.status_code == 302 and response.headers["location"] == link["target_url"]
    assert response.headers["cache-control"] == "no-store"
    response = client.put(
        f"/api/v1/links/{link['id']}",
        json=edit_payload(link, target_url="https://example.org/new?x=1", redirect_type=307),
    )
    assert response.status_code == 200
    assert response.json()["short_url"] == link["short_url"]
    for path in ["/s/permanent", "/q/" + qr["code"]]:
        response = client.get(path)
        assert response.status_code == 307 and response.headers["location"] == "https://example.org/new?x=1"
    assert client.get(f"/api/v1/qrcodes/{qr['id']}/image").content == before
    assert (
        client.get("/api/v1/changes", params={"entity_type": "link", "entity_id": link["id"]}).json()[0][
            "before"
        ]
        == link["target_url"]
    )


def test_rebind_history_single_event(client, app):
    a, b = make_link(client, title="A"), make_link(client, title="B", target_url="https://example.org/B")
    qr = client.get(f"/api/v1/qrcodes/{a['default_qr_id']}").json()
    image_url = f"/api/v1/qrcodes/{qr['id']}/image"
    before = client.get(image_url).content
    assert client.get("/q/" + qr["code"]).headers["location"] == a["target_url"]
    response = client.post(f"/api/v1/qrcodes/{qr['id']}/binding", json={"link_id": b["id"]})
    assert response.status_code == 200 and response.json()["public_url"] == qr["public_url"]
    assert client.get("/q/" + qr["code"]).headers["location"] == b["target_url"]
    assert client.get(image_url).content == before
    assert client.get("/api/v1/statistics").json()["pv"] == 2
    assert client.get("/api/v1/statistics", params={"qr_id": qr["id"]}).json()["pv"] == 2
    for link in [a, b]:
        assert client.get("/api/v1/statistics", params={"link_id": link["id"]}).json()["pv"] == 1
    with app.state.sessions() as db:
        events = db.scalars(select(Visit).order_by(Visit.id)).all()
        assert [(v.link_id, v.qr_id) for v in events] == [(a["id"], qr["id"]), (b["id"], qr["id"])]


def test_quota_concurrency_across_short_and_qr(client, app):
    link = make_link(client, max_visits=7)
    qr = client.get(f"/api/v1/qrcodes/{link['default_qr_id']}").json()
    for _ in range(3):
        assert client.head("/s/" + link["code"]).status_code == 302
    paths = ["/s/" + link["code"], "/q/" + qr["code"]]

    # Independent client requests use independent sessions/connections and real InnoDB row locks.
    def visit(i):
        return client.get(paths[i % 2]).status_code

    with ThreadPoolExecutor(max_workers=20) as pool:
        statuses = list(pool.map(visit, range(40)))
    assert statuses.count(302) == 7
    assert statuses.count(410) == 33
    with app.state.sessions() as db:
        assert db.get(Link, link["id"]).visit_count == 7
        assert db.scalar(select(func.count()).select_from(Visit)) == 7
    assert client.head(paths[0]).status_code == 410
    assert client.get("/api/v1/statistics").json()["pv"] == 7
    response = client.put(f"/api/v1/links/{link['id']}", json=edit_payload(link, max_visits=8))
    assert response.status_code == 200 and response.json()["visit_count"] == 7
    assert client.get(paths[0]).status_code == 302
    assert client.get(paths[1]).status_code == 410


@pytest.mark.parametrize(
    "field,value,status",
    [
        ("enabled", False, 410),
        ("starts_at", "2099-01-01T00:00:00+08:00", 403),
        ("expires_at", "2020-01-01T00:00:00Z", 410),
    ],
)
def test_link_states(client, field, value, status):
    link = make_link(client, **{field: value})
    assert client.get("/s/" + link["code"]).status_code == status
    assert client.get("/api/v1/statistics").json()["pv"] == 0


def test_time_boundaries():
    from backend.app import link_status

    at = datetime(2026, 10, 26, 0, 0)
    link = Link(enabled=True, deleted=False, visit_count=0, starts_at=at, expires_at=at + timedelta(hours=1))
    assert link_status(link, at) == "active"
    assert link_status(link, at - timedelta(microseconds=1)) == "scheduled"
    assert link_status(link, at + timedelta(hours=1)) == "expired"


def test_deletion_requires_ack_reserves_code(client):
    link = make_link(client, code="never-reuse")
    response = client.post("/api/v1/links/batch", json={"ids": [link["id"]], "action": "delete"})
    assert response.status_code == 409 and response.json()["detail"]["affected_qrcodes"] == 1
    assert (
        client.post(
            "/api/v1/links/batch", json={"ids": [link["id"]], "action": "delete", "confirm_bound": True}
        ).status_code
        == 200
    )
    assert client.get("/s/never-reuse").status_code == 410
    assert (
        client.post(
            "/api/v1/links",
            json={"title": "复用", "code": "never-reuse", "target_url": "https://example.org"},
        ).status_code
        == 409
    )
    qr = client.get(f"/api/v1/qrcodes/{link['default_qr_id']}").json()
    assert client.get("/q/" + qr["code"]).status_code == 410
    replacement = make_link(client)
    assert (
        client.post(f"/api/v1/qrcodes/{qr['id']}/binding", json={"link_id": replacement["id"]}).status_code
        == 200
    )
    assert client.get("/q/" + qr["code"]).status_code == 302


def test_independent_qr_disable_and_delete(client):
    link = make_link(client)
    qr = client.get(f"/api/v1/qrcodes/{link['default_qr_id']}").json()
    assert (
        client.post("/api/v1/qrcodes/batch", json={"ids": [qr["id"]], "action": "disable"}).status_code == 200
    )
    assert client.get("/q/" + qr["code"]).status_code == 410
    assert client.get("/s/" + link["code"]).status_code == 302
    client.post("/api/v1/qrcodes/batch", json={"ids": [qr["id"]], "action": "enable"})
    assert client.get("/q/" + qr["code"]).status_code == 302
    assert client.delete(f"/api/v1/qrcodes/{qr['id']}").status_code == 200
    assert client.get("/q/" + qr["code"]).status_code == 410


@pytest.mark.parametrize(
    "content_type,content",
    [("url", "https://example.com/a?x=1&y=2"), ("text", "你好，LinkFlow！\n中文文本、换行与标点。")],
)
def test_static_immutable_and_decode(client, content_type, content):
    response = client.post(
        "/api/v1/qrcodes",
        json={"kind": "static", "title": "固定内容", "content_type": content_type, "content": content},
    )
    assert response.status_code == 201, response.text
    qr = response.json()
    image = client.get(f"/api/v1/qrcodes/{qr['id']}/image?size=512")
    assert zxingcpp.read_barcode(Image.open(BytesIO(image.content))).text == content
    assert client.post(f"/api/v1/qrcodes/{qr['id']}/binding", json={"link_id": 1}).status_code == 422
    assert (
        client.put(f"/api/v1/qrcodes/{qr['id']}", json={"title": "修改", "content": "不能改"}).status_code
        == 422
    )
    assert (
        client.post("/api/v1/qrcodes/batch", json={"ids": [qr["id"]], "action": "disable"}).status_code == 422
    )
    assert client.get("/q/" + qr["code"]).status_code == 404
    assert client.get("/api/v1/statistics").json()["pv"] == 0


@pytest.mark.parametrize("size", [512, 1024, 2048])
@pytest.mark.parametrize("with_logo", [False, True])
def test_qr_png_svg_and_logo_decode(client, app, size, with_logo):
    logo_id = None
    if with_logo:
        logo = Image.new("RGB", (128, 128), "#087f75")
        draw = ImageDraw.Draw(logo)
        draw.rectangle((36, 28, 49, 100), fill="white")
        draw.rectangle((36, 87, 95, 100), fill="white")
        buf = BytesIO()
        logo.save(buf, "PNG")
        response = client.post(
            "/api/v1/uploads/logo", files={"file": ("logo.png", buf.getvalue(), "image/png")}
        )
        assert response.status_code == 201, response.text
        logo_id = response.json()["id"]
    link = make_link(client)
    response = client.post(
        "/api/v1/qrcodes",
        json={"title": "彩色", "link_id": link["id"], "foreground": "#087f75", "logo_id": logo_id},
    )
    assert response.status_code == 201, response.text
    qr = response.json()
    png = client.get(f"/api/v1/qrcodes/{qr['id']}/image", params={"size": size, "download": True})
    assert zxingcpp.read_barcode(Image.open(BytesIO(png.content))).text == qr["public_url"]
    assert "attachment" in png.headers["content-disposition"]
    svg = client.get(f"/api/v1/qrcodes/{qr['id']}/image?fmt=svg&size={size}")
    root = ET.fromstring(svg.content)
    assert root.tag.endswith("svg") and b"<script" not in svg.content
    assert (b"data:image/png;base64," in svg.content) == with_logo
    # Recover SVG modules into an image independently; verifies actual SVG data encodes the same text.
    n = int(root.attrib["viewBox"].split()[-1])
    raster = Image.new("RGB", (n * 8, n * 8), "white")
    draw = ImageDraw.Draw(raster)
    import re

    path = root.find("{http://www.w3.org/2000/svg}path").attrib["d"]
    for x, y in re.findall(r"M(\d+),(\d+)h1v1h-1z", path):
        x, y = int(x) * 8, int(y) * 8
        draw.rectangle((x, y, x + 7, y + 7), fill="black")
    assert zxingcpp.read_barcode(raster).text == qr["public_url"]


def test_validation_upload_and_capacity(client):
    for target in [
        "javascript:alert(1)",
        "https://example.com/\r\nx",
        "https://user:pass@example.com",
        "http://testserver/s/loop",
        "https://example.com\\bad",
    ]:
        assert client.post("/api/v1/links", json={"title": "bad", "target_url": target}).status_code == 422
    assert (
        client.post(
            "/api/v1/links", json={"title": "bad", "code": "UPPER", "target_url": "https://example.org"}
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/links",
            json={"title": "bad", "starts_at": "2026-01-01T00:00:00", "target_url": "https://example.org"},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/qrcodes",
            json={
                "kind": "static",
                "title": "bad",
                "content_type": "text",
                "content": "x",
                "foreground": "#cccccc",
            },
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/qrcodes",
            json={"kind": "static", "title": "bad", "content_type": "text", "content": "中" * 4096},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/uploads/logo",
            files={"file": ("fake.png", b"<svg><script>alert(1)</script></svg>", "image/png")},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/uploads/logo", files={"file": ("huge.png", b"x" * (2 * 1024 * 1024 + 1), "image/png")}
        ).status_code
        == 413
    )
    huge = BytesIO()
    Image.new("RGB", (4097, 1)).save(huge, "PNG")
    assert (
        client.post(
            "/api/v1/uploads/logo", files={"file": ("wide.png", huge.getvalue(), "image/png")}
        ).status_code
        == 422
    )


def test_search_pagination_batch_atomic(client):
    for i in range(23):
        make_link(client, title=f"文档-{i}", note="100%_测试" if i == 0 else "普通")
    assert client.get("/api/v1/links?page=2").json()["total"] == 23
    assert len(client.get("/api/v1/links?page=2").json()["items"]) == 3
    found = client.get("/api/v1/links", params={"search": "100%_"}).json()
    assert found["total"] == 1
    identifier = found["items"][0]["id"]
    assert (
        client.post("/api/v1/links/batch", json={"ids": [identifier, 99999], "action": "disable"}).status_code
        == 404
    )
    assert client.get(f"/api/v1/links/{identifier}").json()["enabled"] is True
    assert (
        client.post("/api/v1/links/batch", json={"ids": [identifier], "action": "disable"}).status_code == 200
    )
    assert client.get("/api/v1/links?status=disabled").json()["total"] == 1


def test_analytics_uv_source_wechat_and_proxy(client, app):
    link = make_link(client)
    path = "/s/" + link["code"]
    ua = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) Mobile/15E148 MicroMessenger/8.0"
    for forged_ip in ["1.1.1.1", "2.2.2.2"]:
        assert (
            client.get(
                path,
                headers={
                    "user-agent": ua,
                    "referer": "https://source.example/path?secret=1",
                    "x-real-ip": forged_ip,
                },
            ).status_code
            == 302
        )
    data = client.get("/api/v1/statistics").json()
    assert data["pv"] == 2 and data["uv"] == 1
    assert data["browsers"] == [{"name": "微信", "count": 2}]
    assert data["sources"] == [{"name": "source.example", "count": 2}]
    assert data["devices"] == [{"name": "手机", "count": 2}]
    app.state.settings.trusted_proxy_cidrs = "10.0.0.0/8"
    with TestClient(
        app, base_url="http://testserver", client=("10.0.0.2", 1234), follow_redirects=False
    ) as trusted:
        trusted.get(path, headers={"user-agent": ua, "x-real-ip": "3.3.3.3"})
    assert client.get("/api/v1/statistics").json()["uv"] == 2


def test_auth_csrf_origin_host_logout_and_password(client, app):
    with TestClient(app, base_url="http://testserver") as anonymous:
        assert anonymous.get("/api/v1/links").status_code == 401
        assert (
            anonymous.post(
                "/api/v1/auth/login",
                headers={"origin": "https://evil.example"},
                json={"username": "admin", "password": "Test-password-2026"},
            ).status_code
            == 403
        )
    assert client.get("/api/v1/links", headers={"host": "evil.example"}).status_code == 400
    assert (
        client.post(
            "/api/v1/links",
            headers={"x-csrf-token": "bad"},
            json={"title": "x", "target_url": "https://example.org"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/v1/auth/password", json={"current_password": "wrong", "new_password": "New-password-2026"}
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/v1/auth/password",
            json={"current_password": "Test-password-2026", "new_password": "New-password-2026"},
        ).status_code
        == 200
    )
    assert client.get("/api/v1/auth/me").status_code == 401
    assert (
        client.post(
            "/api/v1/auth/login", json={"username": "admin", "password": "Test-password-2026"}
        ).status_code
        == 401
    )
    response = client.post("/api/v1/auth/login", json={"username": "admin", "password": "New-password-2026"})
    assert response.status_code == 200
    client.headers["x-csrf-token"] = response.json()["csrf_token"]
    assert client.post("/api/v1/auth/logout").status_code == 200
    assert client.get("/api/v1/auth/me").status_code == 401


def test_login_rate_limit_and_expired_session(client, app):
    with app.state.sessions() as db:
        for session in db.scalars(select(Session)):
            session.expires_at = now() - timedelta(seconds=1)
        db.commit()
    assert client.get("/api/v1/auth/me").status_code == 401
    for _ in range(10):
        assert (
            client.post(
                "/api/v1/auth/login", json={"username": "admin", "password": "wrong-password"}
            ).status_code
            == 401
        )
    assert (
        client.post(
            "/api/v1/auth/login", json={"username": "admin", "password": "Test-password-2026"}
        ).status_code
        == 429
    )


def test_get_only_and_unknown_paths(client):
    assert client.get("/s/missing").status_code == 404
    assert client.get("/q/missing").status_code == 404
    assert client.post("/s/missing").status_code == 405
    assert client.get("/api/v1/statistics?start=2026-10-26&end=2026-10-01").status_code == 422


def test_missing_logo_and_stats_midnight(client, app):
    link = make_link(client)
    with app.state.sessions() as db:
        db.add(
            Visit(
                link_id=link["id"],
                visitor_key="x" * 64,
                visited_at=datetime(2026, 10, 25, 16, 0),
                browser="Chrome",
                os="Other",
                device="电脑或其他",
            )
        )
        db.add(
            Visit(
                link_id=link["id"],
                visitor_key="x" * 64,
                visited_at=datetime(2026, 10, 25, 15, 59, 59),
                browser="Chrome",
                os="Other",
                device="电脑或其他",
            )
        )
        db.commit()
    stats = client.get("/api/v1/statistics?start=2026-10-26&end=2026-10-26").json()
    assert stats["pv"] == 1 and stats["trend"][0]["day"] == "2026-10-26"


def test_transaction_failure_rolls_back_quota(client, app, monkeypatch):
    from sqlalchemy.exc import SQLAlchemyError
    from sqlalchemy.orm import Session as DBSession

    link = make_link(client, max_visits=1)
    original = DBSession.commit

    def failed_commit(self):
        raise SQLAlchemyError("simulated commit failure")

    monkeypatch.setattr(DBSession, "commit", failed_commit)
    response = client.get("/s/" + link["code"])
    assert response.status_code == 503 and "location" not in response.headers
    monkeypatch.setattr(DBSession, "commit", original)
    with app.state.sessions() as db:
        assert db.get(Link, link["id"]).visit_count == 0
        assert db.scalar(select(func.count()).select_from(Visit)) == 0
    assert client.get("/s/" + link["code"]).status_code == 302


def test_normalized_self_redirect_and_invalid_style(client):
    for path in ["/s%2Floop", "/else/../s/loop", "//q/loop"]:
        assert (
            client.post(
                "/api/v1/links", json={"title": "loop", "target_url": "http://testserver" + path}
            ).status_code
            == 422
        )
    for values in [{"foreground": "#ffffff", "background": "#102a43"}, {"enabled": False}, {"title": "   "}]:
        payload = {"kind": "static", "title": "test", "content": "content", "content_type": "text", **values}
        assert client.post("/api/v1/qrcodes", json=payload).status_code == 422


def test_configuration_guards(tmp_path):
    from backend.config import Settings

    valid = dict(
        database_url="mysql+pymysql://none@localhost/unused",
        public_base_url="https://links.example.com",
        allowed_hosts="links.example.com",
        admin_password="valid-long-password",
        app_secret="s" * 48,
        data_dir=str(tmp_path),
        trusted_proxy_cidrs="",
        development=False,
    )
    Settings(**valid).validate()
    for field, value in [
        ("app_secret", "CHANGE_ME"),
        ("admin_password", "short"),
        ("public_base_url", "http://links.example.com"),
        ("public_base_url", "https://links.example.com/subpath"),
        ("allowed_hosts", "*"),
        ("trusted_proxy_cidrs", "0.0.0.0/0"),
    ]:
        with pytest.raises(ValueError):
            Settings(**{**valid, field: value}).validate()
