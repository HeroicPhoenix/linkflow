"""Prepare the database, run Supervisor, and mirror container output to the NAS volume."""

import errno
import logging
import os
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from alembic import command
from alembic.config import Config

from backend.bootstrap import initialize_admin
from backend.config import MYSQL_CONNECT_ARGS, Settings
from backend.diagnostics import db_failure, db_target, log_event

# Connectivity and account failures can clear while this process is still running.
RETRYABLE_MYSQL_CODES = {1040, 1044, 1045, 1049, 1129, 1130, 2002, 2003, 2005, 2006, 2013, 2055, 3118}
LOG_TIMEZONE = ZoneInfo("Asia/Shanghai")


def daily_log_path(log_dir, created):
    day = datetime.fromtimestamp(created, LOG_TIMEZONE)
    return Path(log_dir) / day.strftime("%Y/%m/%d") / "linkflow.log"


class ContainerLogFile(logging.FileHandler):
    """Append each record to its Shanghai calendar day; retain all previous days."""

    def __init__(self, log_dir):
        self.log_dir = Path(log_dir).resolve()
        path = daily_log_path(self.log_dir, time.time())
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
        super().__init__(path, encoding="utf-8")

    def emit(self, record):
        try:
            path = daily_log_path(self.log_dir, record.created)
            if str(path) != self.baseFilename:
                if self.stream:
                    self.stream.close()
                    self.stream = None
                self.baseFilename = str(path)
                path.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
            super().emit(record)
        except Exception:
            self.handleError(record)

    def handleError(self, record):
        # An unwritable NAS volume should not take down a working service or flood Docker logs.
        logging.getLogger().removeHandler(self)
        exc = sys.exc_info()[1]
        log_event(
            logging.ERROR,
            "container.log_file_write_failed",
            path=self.baseFilename,
            error_type=type(exc).__name__,
            os_errno=getattr(exc, "errno", None),
        )


def configure_logging(log_dir):
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    path = daily_log_path(Path(log_dir).resolve(), time.time())
    log_event(logging.INFO, "container.logging_startup", path=str(path), uid=os.getuid())
    try:
        handler = ContainerLogFile(log_dir)
    except OSError as exc:
        log_event(
            logging.ERROR,
            "container.log_file_unavailable",
            path=str(path),
            error_type=type(exc).__name__,
            os_errno=exc.errno,
            os_error=errno.errorcode.get(exc.errno),
            uid=os.getuid(),
        )
    else:
        logging.getLogger().addHandler(handler)
        log_event(
            logging.INFO, "container.log_file_ready", path=handler.baseFilename, timezone="Asia/Shanghai"
        )


def prepare_database(settings):
    target = db_target(settings.url)
    migration = Config("/app/alembic.ini")
    migration.attributes["configure_logger"] = False
    for step, operation in (
        ("migration", lambda: command.upgrade(migration, "head")),
        ("admin_init", lambda: initialize_admin(settings)),
    ):
        retry_seconds = 2
        while True:
            started = time.monotonic()
            try:
                operation()
            except Exception as exc:
                failure = db_failure(exc)
                retry = failure.get("mysql_code") in RETRYABLE_MYSQL_CODES or failure.get(
                    "connection_invalidated", False
                )
                log_event(
                    logging.ERROR,
                    "database.bootstrap_failed",
                    step=step,
                    retry_seconds=retry_seconds if retry else None,
                    duration_ms=round((time.monotonic() - started) * 1000),
                    **target,
                    **failure,
                )
                if not retry:
                    return False
                time.sleep(retry_seconds)
                retry_seconds = min(retry_seconds * 2, 30)
            else:
                log_event(
                    logging.INFO,
                    "database.bootstrap_ready",
                    step=step,
                    duration_ms=round((time.monotonic() - started) * 1000),
                    **target,
                )
                break
    return True


def supervise():
    with subprocess.Popen(
        ["supervisord", "-c", "/etc/supervisord.conf"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
    ) as process:

        def relay_stop(signum, _frame):
            try:
                process.send_signal(signum)
            except ProcessLookupError:
                pass

        signal.signal(signal.SIGTERM, relay_stop)
        signal.signal(signal.SIGINT, relay_stop)
        output_logger = logging.getLogger("linkflow.container.output")
        for line in process.stdout:
            output_logger.info("%s", line.rstrip("\n"))
        status = process.wait()
    log_event(
        logging.INFO if status == 0 else logging.ERROR, "container.supervisor_exited", returncode=status
    )
    return status if status >= 0 else 128 - status


def main():
    configure_logging(os.getenv("LOG_DIR", "/app/logs"))
    try:
        settings = Settings()
        settings.validate()
        for directory in ("/tmp/nginx", "/tmp/supervisor"):
            Path(directory).mkdir(exist_ok=True)
        Path("/tmp/nginx/allowed-hosts.conf").write_text(
            "\n".join(f'"{h}" 1;' for h in settings.hosts) + "\n"
        )
        Path("/tmp/nginx/trusted-proxies.conf").write_text(
            "\n".join(f"set_real_ip_from {p};" for p in settings.proxies) + "\n"
        )
    except (OSError, ValueError) as exc:
        log_event(logging.ERROR, "container.configuration_failed", error_type=type(exc).__name__)
        raise SystemExit(
            "LinkFlow configuration failed. Check database, public host and NAS volume settings."
        ) from None
    log_event(logging.INFO, "container.startup", **db_target(settings.url), **MYSQL_CONNECT_ARGS)
    if not prepare_database(settings):
        return 1
    return supervise()


if __name__ == "__main__":
    sys.exit(main())
