"""Isolated local verification of the built AMD64 image and HTTPS gateway template.

Requires the local disposable MySQL instance at port 13316, never production.
Creates/drops only linkflow_container_test and linkflow_restore_test there.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import httpx
import pymysql

ROOT = Path(__file__).resolve().parents[1]
ARTIFACTS = ROOT / ".artifacts" / "container"
ARTIFACTS.mkdir(parents=True, exist_ok=True)
NETWORK = "linkflow-verify-local"
APP = "linkflow-verify-app"
EDGE = "linkflow-verify-edge"
IMAGE = os.getenv("LINKFLOW_VERIFY_IMAGE", "linkflow:local-test")
PASSWORD = "Container-test-password-2026"
SECRET = "container-test-secret-never-use-in-production-2026"
checks = []


def run(*args, **kwargs):
    return subprocess.run(args, check=True, capture_output=True, text=True, **kwargs).stdout.strip()


def passed(name):
    checks.append(name)
    print("PASS:", name, flush=True)


def request_events(request_id):
    output = subprocess.run(["docker", "logs", APP], check=True, capture_output=True, text=True)
    events = []
    for line in (output.stdout + output.stderr).splitlines():
        if request_id in line and "{" in line:
            events.append(json.loads(line[line.index("{") :]))
    return events


def wait_ready(client):
    for _ in range(40):
        try:
            if client.get("/api/v1/health").status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(1)
    raise RuntimeError("Container did not become ready")


def wait_for(check, description):
    for _ in range(40):
        if check():
            return
        time.sleep(0.5)
    raise RuntimeError(description)


for resource, names in (("container", (APP, EDGE)), ("network", (NETWORK,))):
    for name in names:
        probe = subprocess.run(["docker", resource, "inspect", name], capture_output=True)
        if probe.returncode == 0:
            raise RuntimeError(f"Refusing to replace an existing {resource}: {name}")
connection = pymysql.connect(host="127.0.0.1", port=13316, user="root", autocommit=True)
with connection.cursor() as cursor:
    cursor.execute("SELECT @@datadir")
    if Path(cursor.fetchone()[0]).resolve() != (ROOT / ".artifacts/mysql").resolve():
        connection.close()
        raise RuntimeError(
            "Container verification requires this project's disposable .artifacts/mysql instance"
        )
created_schemas = []
created_user = False
try:
    with connection.cursor() as cursor:
        for schema in ("linkflow_container_test", "linkflow_restore_test"):
            cursor.execute(f"CREATE DATABASE `{schema}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
            created_schemas.append(schema)
        cursor.execute("CREATE USER 'lf_container'@'%%' IDENTIFIED BY %s", (PASSWORD,))
        created_user = True
        cursor.execute("GRANT ALL ON linkflow_container_test.* TO 'lf_container'@'%'")
        cursor.execute("GRANT ALL ON linkflow_restore_test.* TO 'lf_container'@'%'")
    run("docker", "network", "create", NETWORK)
    config = json.loads(run("docker", "network", "inspect", NETWORK))[0]
    import ipaddress

    network = ipaddress.ip_network(config["IPAM"]["Config"][0]["Subnet"])
    edge_ip = str(network.network_address + 3)
    data = ARTIFACTS / "data"
    data.mkdir(exist_ok=True)
    data.chmod(0o755)
    logs_dir = ARTIFACTS / "root-logs"
    logs_dir.mkdir(exist_ok=True)
    logs_dir.chmod(0o755)
    run(
        "openssl",
        "req",
        "-x509",
        "-newkey",
        "rsa:2048",
        "-nodes",
        "-days",
        "1",
        "-subj",
        "/CN=localhost",
        "-addext",
        "subjectAltName=DNS:localhost,IP:127.0.0.1",
        "-keyout",
        str(ARTIFACTS / "localhost.key"),
        "-out",
        str(ARTIFACTS / "localhost.crt"),
    )
    edge = (
        (ROOT / "deploy/aliyun-nginx-frp.conf.example").read_text().replace("link.example.com", "localhost")
    )
    edge = edge.replace("127.0.0.1:18092", APP + ":8080").replace(
        "/etc/nginx/certs/localhost.fullchain.pem", "/test/localhost.crt"
    )
    edge = edge.replace("/etc/nginx/certs/localhost.key", "/test/localhost.key")
    (ARTIFACTS / "edge.conf").write_text("events {}\nhttp {\ninclude /etc/nginx/mime.types;\n" + edge + "\n}")

    def start_app(schema="linkflow_container_test", data_path=data):
        env = {
            "DB_HOST": "host.docker.internal",
            "DB_PORT": "13316",
            "DB_NAME": schema,
            "DB_USER": "lf_container",
            "DB_PASSWORD": PASSWORD,
            "ADMIN_PASSWORD": PASSWORD,
            "APP_SECRET": SECRET,
            "PUBLIC_BASE_URL": "https://localhost:18443",
            # Domain only: intentionally exclude the probe's loopback IP.
            "ALLOWED_HOSTS": "localhost",
            "ICP_TEXT": "示例ICP备案号",
            "PSB_TEXT": "示例公网备案号",
            "TRUSTED_PROXY_CIDRS": edge_ip + "/32",
            "DEVELOPMENT": "false",
            "NGINX_INTERNAL": "true",
            "TZ": "Asia/Shanghai",
            "LOG_DIR": "/app/logs",
        }
        command = [
            "docker",
            "run",
            "-d",
            "--name",
            APP,
            "--network",
            NETWORK,
            "--restart",
            "always",
            # This local engine defaults to 1s; give shutdown a deterministic test budget.
            "--stop-timeout",
            "10",
            "--health-interval",
            "2s",
            "--health-start-period",
            "5s",
            "-p",
            "127.0.0.1:18092:8080",
            "-v",
            f"{data_path}:/app/data",
            "-v",
            f"{logs_dir}:/app/logs",
        ]
        for key, value in env.items():
            command.extend(["-e", f"{key}={value}"])
        run(*command, IMAGE)

    with connection.cursor() as cursor:
        cursor.execute("ALTER USER 'lf_container'@'%' ACCOUNT LOCK")
    try:
        start_app()
        wait_for(
            lambda: '"event":"database.bootstrap_failed"' in run("docker", "logs", APP),
            "Expected database bootstrap failure while account was locked",
        )
        assert run("docker", "inspect", APP, "--format", "{{.RestartCount}}") == "0"
    finally:
        with connection.cursor() as cursor:
            cursor.execute("ALTER USER 'lf_container'@'%' ACCOUNT UNLOCK")
    run(
        "docker",
        "run",
        "-d",
        "--name",
        EDGE,
        "--network",
        NETWORK,
        "--ip",
        edge_ip,
        "-p",
        "127.0.0.1:18443:443",
        "-v",
        f"{ARTIFACTS}:/test:ro",
        "nginx:1.28.2-alpine",
        "nginx",
        "-c",
        "/test/edge.conf",
        "-g",
        "daemon off;",
    )
    with httpx.Client(
        base_url="https://localhost:18443", verify=False, follow_redirects=False, timeout=10, trust_env=False
    ) as client:
        wait_ready(client)
        startup_logs = subprocess.run(["docker", "logs", APP], check=True, capture_output=True, text=True)
        assert "supervisord started" in startup_logs.stdout
        assert '"event":"database.bootstrap_ready","step":"migration"' in startup_logs.stdout
        assert '"event":"database.ready"' in startup_logs.stdout
        ready_log = next(
            record
            for line in startup_logs.stdout.splitlines()
            if line.startswith("{")
            and (record := json.loads(line)).get("event") == "container.log_file_ready"
        )
        assert re.fullmatch(r"/app/logs/\d{4}/\d{2}/\d{2}/linkflow\.log", ready_log["path"])
        assert ready_log["timezone"] == "Asia/Shanghai"
        log_file = logs_dir / Path(ready_log["path"]).relative_to("/app/logs")
        assert log_file.parent != data / "logs"
        assert log_file.parent.stat().st_mode & 0o777 == 0o755
        assert log_file.stat().st_mode & 0o777 == 0o644
        wait_for(
            lambda: '"event":"database.connection_opened"' in log_file.read_text(),
            "Expected successful physical MySQL connection in mounted log",
        )
        home = client.get("/")
        assert home.status_code == 200
        wait_for(
            lambda: home.headers["x-request-id"] in log_file.read_text(),
            "Expected homepage access in mounted log",
        )
        assert run("docker", "inspect", APP, "--format", "{{.RestartCount}}") == "0"
        passed("Startup waited for MySQL and completed without restarting when the account was unlocked")
        old_probe = subprocess.run(
            [
                "docker",
                "exec",
                APP,
                "python",
                "-c",
                "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/v1/health',timeout=3)",
            ],
            capture_output=True,
            text=True,
        )
        assert old_probe.returncode != 0 and "HTTP Error 400" in old_probe.stderr
        run("docker", "exec", APP, "python", "/app/deploy/healthcheck.py")
        for _ in range(15):
            if run("docker", "inspect", APP, "--format", "{{.State.Health.Status}}") == "healthy":
                break
            time.sleep(1)
        else:
            raise RuntimeError("Docker healthcheck did not become healthy with domain-only allowed hosts")
        passed(
            "Domain-only Host policy reproduces old HTTP 400; new local probe and Docker healthy status pass"
        )
        site = client.get("/api/v1/site-config")
        assert set(site.json()) == {"icp", "psb"} and site.json()["psb"]["visible"]
        assert client.get("/psb-badge.png").status_code == 200
        missing = client.get("/s/footer-missing-test")
        assert missing.status_code == 404 and "示例公网备案号" in missing.text
        passed("Public ICP/PSB settings, local badge and redirect error footer work before login")
        assert client.get("/").status_code == 200
        assert run("docker", "exec", APP, "id", "-u") == "0"
        assert (
            run("docker", "exec", APP, "sha256sum", "/app/LICENSE").split()[0]
            == hashlib.sha256((ROOT / "LICENSE").read_bytes()).hexdigest()
        )
        assert (
            run("docker", "exec", APP, "sha256sum", "/app/NOTICE").split()[0]
            == hashlib.sha256((ROOT / "NOTICE").read_bytes()).hexdigest()
        )
        host_config = json.loads(run("docker", "inspect", APP))[0]["HostConfig"]
        assert not host_config["ReadonlyRootfs"] and not host_config.get("Tmpfs")
        assert not host_config.get("Init") and not host_config["SecurityOpt"]
        assert not host_config["CapDrop"] and host_config["Memory"] == 0
        run("docker", "exec", APP, "nginx", "-t")
        run("docker", "exec", EDGE, "nginx", "-t", "-c", "/test/edge.conf")
        passed("Default root user, ordinary mount permissions, Nginx configurations and HTTPS readiness")
        rejected_password = "verification-only-secret-wrong"
        rejected = client.post(
            "/api/v1/auth/login?private=verification-only-query",
            json={"username": "admin", "password": rejected_password},
        )
        assert rejected.status_code == 401
        rejected_id = rejected.headers["x-request-id"]
        events = request_events(rejected_id)
        assert any(e["event"] == "auth.login" and e["outcome"] == "invalid_credentials" for e in events)
        assert any(e["event"] == "nginx.access" and e["upstream_status"] == "401" for e in events)
        assert "verification-only-" not in json.dumps(events)
        wait_for(lambda: rejected_id in log_file.read_text(), "Expected rejected request in NAS log file")
        request_lines = [line for line in log_file.read_text().splitlines() if rejected_id in line]
        assert any('"event":"nginx.access"' in line for line in request_lines)
        assert any('"event":"auth.login"' in line for line in request_lines)
        assert "verification-only-" not in "\n".join(request_lines)
        response = client.post("/api/v1/auth/login", json={"username": "admin", "password": PASSWORD})
        assert response.status_code == 200, response.text
        assert "Secure" in response.headers["set-cookie"] and "HttpOnly" in response.headers["set-cookie"]
        assert any(
            e["event"] == "auth.login" and e["outcome"] == "success" and e["admin_id"] == 1
            for e in request_events(response.headers["x-request-id"])
        )
        client.headers["x-csrf-token"] = response.json()["csrf_token"]
        passed("Production secure session cookie and authenticated writes through HTTPS gateway")
        passed(
            "Docker logs correlate Nginx and API request IDs, record failed and successful login, omit secrets"
        )

        # Lock only the disposable app account and close its pooled sockets. The test-side
        # root connection remains available, like a successful connection from Navicat.
        with connection.cursor() as cursor:
            cursor.execute("ALTER USER 'lf_container'@'%' ACCOUNT LOCK")
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT ID FROM information_schema.PROCESSLIST WHERE USER = 'lf_container'")
                for (connection_id,) in cursor.fetchall():
                    cursor.execute(f"KILL CONNECTION {int(connection_id)}")
                cursor.execute("SELECT 1")
                assert cursor.fetchone() == (1,)
            blocked = client.get("/api/v1/auth/me")
            assert blocked.status_code == 503
            assert blocked.json() == {"detail": "数据库暂时不可用，请稍后重试"}
            events = request_events(blocked.headers["x-request-id"])
            assert any(
                e["event"] == "database.request_failed"
                and e["mysql_code"] == 3118
                and e["reason"] == "mysql_account_locked"
                for e in events
            ), events
            probe_failure = subprocess.run(
                ["docker", "exec", APP, "python", "/app/deploy/healthcheck.py", "--ready"],
                capture_output=True,
                text=True,
            )
            assert probe_failure.returncode != 0 and "HTTP 503" in probe_failure.stderr
            probe_id = probe_failure.stderr.strip().split("request_id=")[1]
            probe_events = request_events(probe_id)
            assert any(e["event"] == "database.request_failed" for e in probe_events)
            (ARTIFACTS / "mysql-failure.json").write_text(
                json.dumps({"probe": probe_failure.stderr.strip(), "events": probe_events}, indent=2)
            )
            assert client.get("/api/v1/live").status_code == 200
            run("docker", "exec", APP, "python", "/app/deploy/healthcheck.py")
            before = re.findall(r"spawned: 'api' with pid (\d+)", run("docker", "logs", APP))
            run(
                "docker",
                "exec",
                APP,
                "python",
                "-c",
                "import os, signal, sys; os.kill(int(sys.argv[1]), signal.SIGKILL)",
                before[-1],
            )
            wait_for(
                lambda: (
                    len(re.findall(r"spawned: 'api' with pid (\d+)", run("docker", "logs", APP)))
                    > len(before)
                ),
                "Supervisor did not restart the API worker",
            )
            wait_for(
                lambda: client.get("/api/v1/live").status_code == 200,
                "API worker did not recover while MySQL was unavailable",
            )
            assert client.get("/api/v1/health").status_code == 503
            assert run("docker", "inspect", APP, "--format", "{{.RestartCount}}") == "0"
        finally:
            with connection.cursor() as cursor:
                cursor.execute("ALTER USER 'lf_container'@'%' ACCOUNT UNLOCK")
        assert client.get("/api/v1/health").status_code == 200
        assert client.get("/api/v1/auth/me").status_code == 200
        passed(
            "MySQL outage fails readiness but not liveness, and API worker restarts without restarting the container"
        )
        link = client.post(
            "/api/v1/links",
            json={
                "title": "容器验证",
                "code": "container-check",
                "target_url": "https://example.org/container",
                "max_visits": 20,
            },
        ).json()
        assert link.get("id"), link
        qr = client.get(f"/api/v1/qrcodes/{link['default_qr_id']}").json()
        from io import BytesIO

        from PIL import Image

        logo = BytesIO()
        Image.new("RGB", (64, 64), "#087f75").save(logo, "PNG")
        uploaded = client.post(
            "/api/v1/uploads/logo", files={"file": ("logo.png", logo.getvalue(), "image/png")}
        )
        assert uploaded.status_code == 201, uploaded.text
        style = {key: qr[key] for key in ("title", "note", "foreground", "background", "enabled")}
        style["logo_id"] = uploaded.json()["id"]
        assert client.put(f"/api/v1/qrcodes/{qr['id']}", json=style).status_code == 200
        image_url = f"/api/v1/qrcodes/{qr['id']}/image?fmt=png&size=1024"
        before = client.get(image_url).content
        assert before.startswith(b"\x89PNG")
        response = client.get("/q/" + qr["code"], headers={"x-real-ip": "203.0.113.90"})
        assert response.status_code == 302 and response.headers["cache-control"] == "no-store"
        assert response.headers["location"] == "https://example.org/container"
        assert client.post("/s/container-check").status_code == 405
        passed("Logo upload, QR export, method restriction and uncached redirect through the gateway")
        second = client.post(
            "/api/v1/links", json={"title": "新目标", "target_url": "https://example.net/new"}
        ).json()
        assert (
            client.post(f"/api/v1/qrcodes/{qr['id']}/binding", json={"link_id": second["id"]}).status_code
            == 200
        )
        assert client.get("/q/" + qr["code"]).headers["location"] == "https://example.net/new"
        assert client.get(image_url).content == before
        assert client.get("/api/v1/statistics").json()["pv"] == 2
        passed("QR rebinding preserves image, target changes immediately, global PV is not doubled")
        run("docker", "restart", APP)
        wait_ready(client)
        assert rejected_id in log_file.read_text()
        assert '"event":"container.supervisor_exited"' in log_file.read_text()
        assert client.get(image_url).content == before
        assert client.get("/q/" + qr["code"]).headers["location"] == "https://example.net/new"
        passed("Container restart preserves session, mapping, QR image, Logo and event history")
        # Verify the edge overwrites external identity headers, even when the NAS trusts it.
        identity = client.post(
            "/api/v1/links", json={"title": "身份校验", "target_url": "https://example.org/identity"}
        ).json()
        for ip in ("203.0.113.1", "203.0.113.2"):
            client.get("/s/" + identity["code"], headers={"x-real-ip": ip, "x-forwarded-for": ip})
        assert client.get("/api/v1/statistics", params={"link_id": identity["id"]}).json()["uv"] == 1
        passed("Forged real-IP and forwarded-for headers cannot forge visitors through the edge")
        # Quiesce the app, dump the isolated schema and restore to another disposable schema.
        run("docker", "stop", APP)
        dump = subprocess.run(
            [
                "/usr/local/mysql/bin/mysqldump",
                "--no-defaults",
                "--host=127.0.0.1",
                "--port=13316",
                "--user=root",
                "--single-transaction",
                "--no-tablespaces",
                "--set-gtid-purged=OFF",
                "linkflow_container_test",
            ],
            check=True,
            capture_output=True,
        )
        (ARTIFACTS / "backup.sql").write_bytes(dump.stdout)
        subprocess.run(
            [
                "/usr/local/mysql/bin/mysql",
                "--no-defaults",
                "--host=127.0.0.1",
                "--port=13316",
                "--user=root",
                "linkflow_restore_test",
            ],
            input=dump.stdout,
            check=True,
            capture_output=True,
        )
        restored = ARTIFACTS / "restored-data"
        shutil.copytree(data, restored, dirs_exist_ok=True)
        restored.chmod(0o755)
        run("docker", "rm", APP)
        start_app("linkflow_restore_test", restored)
        # Existing Nginx resolves the upstream on startup; reload after its container is recreated.
        run("docker", "restart", EDGE)
        wait_ready(client)
        assert client.get(image_url).content == before
        assert client.get("/api/v1/statistics", params={"qr_id": qr["id"]}).json()["pv"] == 3
        assert client.get("/q/" + qr["code"]).headers["location"] == "https://example.net/new"
        passed(
            "SQL + Logo backup restored into a different MySQL schema and directory with unchanged public QR"
        )
    browser_env = {
        **os.environ,
        "LINKFLOW_E2E_URL": "https://localhost:18443",
        "LINKFLOW_E2E_PASSWORD": PASSWORD,
        "LINKFLOW_E2E_SELF_SIGNED": "1",
    }
    browser = subprocess.run(
        ["npm", "run", "test:e2e"], cwd=ROOT / "frontend", env=browser_env, capture_output=True, text=True
    )
    (ARTIFACTS / "browser-tests.log").write_text(browser.stdout + browser.stderr)
    if browser.returncode:
        raise RuntimeError("Production browser tests failed; see .artifacts/container/browser-tests.log")
    passed(
        "All desktop/mobile browser workflows and registration-footer scenarios pass against the production HTTPS container"
    )
    result = {
        "image": IMAGE,
        "image_id": run("docker", "image", "inspect", IMAGE, "--format", "{{.Id}}"),
        "checks": checks,
        "passed": len(checks),
    }
    (ARTIFACTS / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2))
finally:
    for name in (APP, EDGE):
        logs = subprocess.run(["docker", "logs", name], capture_output=True, text=True)
        (ARTIFACTS / f"{name}.log").write_text(logs.stdout + logs.stderr)
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)
    subprocess.run(["docker", "network", "rm", NETWORK], capture_output=True)
    with connection.cursor() as cursor:
        for schema in created_schemas:
            cursor.execute(f"DROP DATABASE IF EXISTS `{schema}`")
        if created_user:
            cursor.execute("DROP USER IF EXISTS 'lf_container'@'%'")
    connection.close()
