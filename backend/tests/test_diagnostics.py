import json
from concurrent.futures import ThreadPoolExecutor
from socket import create_server
from threading import Event

from fastapi.testclient import TestClient

from backend.app import create_app
from backend.config import MYSQL_CONNECT_ARGS, Settings


def test_mysql_handshake_timeout_returns_correlated_503(monkeypatch, caplog, tmp_path):
    finished = Event()

    def hold_connection(listener):
        with listener.accept()[0]:
            finished.wait(3)

    with create_server(("127.0.0.1", 0)) as listener, ThreadPoolExecutor(max_workers=1) as worker:
        listener.settimeout(2)
        pending = worker.submit(hold_connection, listener)
        port = listener.getsockname()[1]
        monkeypatch.setitem(MYSQL_CONNECT_ARGS, "read_timeout", 0.2)
        app = create_app(
            Settings(
                db_host="127.0.0.1",
                db_port=port,
                db_name="handshake_test",
                db_user="test-user",
                db_password="secret-socket-test-password",
                public_base_url="http://testserver",
                allowed_hosts="testserver",
                admin_password="test-only-password",
                app_secret="test-secret-" + "x" * 40,
                data_dir=str(tmp_path),
                development=True,
                nginx_internal=False,
            )
        )
        try:
            # No lifespan: simulate a running API trying to open a fresh MySQL connection.
            with_response = TestClient(app).get(
                "/api/v1/health?private=secret-query", headers={"X-Request-ID": "a" * 32}
            )
            assert with_response.status_code == 503
            request_id = with_response.headers["X-Request-ID"]
            assert request_id != "a" * 32
            records = [json.loads(r.message) for r in caplog.records if r.name == "uvicorn.error.linkflow"]
            failure = next(record for record in records if record["event"] == "database.request_failed")
            assert failure["request_id"] == request_id and failure["db_port"] == port
            assert failure["mysql_code"] == 2013 and failure["os_error_type"] == "TimeoutError"
            assert failure["db_operation"] == "connection_or_transaction"
            assert "secret-" not in caplog.text
        finally:
            app.state.engine.dispose()
            finished.set()
            pending.result()
