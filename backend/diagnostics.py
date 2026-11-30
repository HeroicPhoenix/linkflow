"""Structured operational logs with an explicit list of non-secret fields."""

import json
import logging
from datetime import UTC, datetime
from errno import errorcode

from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

logger = logging.getLogger("uvicorn.error.linkflow")

MYSQL_FAILURES = {
    1040: "mysql_connection_limit",
    1044: "schema_access_denied",
    1045: "mysql_auth_rejected",
    1049: "schema_missing",
    1054: "schema_column_missing",
    1129: "mysql_client_blocked",
    1130: "mysql_client_not_allowed",
    1142: "mysql_permission_denied",
    1146: "schema_table_missing",
    1205: "lock_wait_timeout",
    1213: "transaction_deadlock",
    2003: "mysql_connect_failed",
    2005: "mysql_host_unknown",
    2006: "mysql_connection_closed",
    2013: "mysql_connection_lost",
    2026: "mysql_tls_failed",
    3118: "mysql_account_locked",
}


def log_event(level, event, **fields):
    record = {"time": datetime.now(UTC).isoformat(timespec="milliseconds"), "event": event, **fields}
    logger.log(level, json.dumps(record, ensure_ascii=True, separators=(",", ":")))


def db_target(url):
    return {"db_host": url.host, "db_port": url.port or 3306, "db_name": url.database}


def db_failure(exc):
    # SQLAlchemy and driver error messages may contain SQL, bound values or connection details.
    details = {"error_type": type(exc).__name__, "reason": "database_operation_failed"}
    if isinstance(exc, PoolTimeoutError):
        details["reason"] = "pool_checkout_timeout"
    if isinstance(exc, DBAPIError):
        original = exc.orig
        args = getattr(original, "args", ())
        code = args[0] if args and type(args[0]) is int else None
        details.update(
            driver_error_type=type(original).__name__,
            mysql_code=code,
            reason=MYSQL_FAILURES.get(code, details["reason"]),
            connection_invalidated=exc.connection_invalidated,
            db_operation="statement" if exc.statement is not None else "connection_or_transaction",
        )
        # PyMySQL wraps socket connect errors and may chain the underlying OS error.
        cause = (
            getattr(original, "original_exception", None)
            or getattr(original, "__cause__", None)
            or getattr(original, "__context__", None)
        )
        if isinstance(cause, OSError):
            details.update(
                os_error_type=type(cause).__name__,
                os_errno=cause.errno,
                os_error=errorcode.get(cause.errno),
            )
    return details
