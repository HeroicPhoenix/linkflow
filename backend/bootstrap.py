import logging
from time import monotonic

from sqlalchemy import create_engine, select
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from backend.config import MYSQL_CONNECT_ARGS
from backend.diagnostics import db_failure, db_target, log_event
from backend.models import Admin
from backend.security import password_hasher


def initialize_admin(settings):
    url = make_url(settings.url)
    target = db_target(url)
    engine = create_engine(url, connect_args=MYSQL_CONNECT_ARGS, hide_parameters=True)
    started = monotonic()
    log_event(logging.INFO, "database.startup", **target)
    try:
        with Session(engine) as db:
            if db.scalar(select(Admin.id).limit(1)) is None:
                db.add(
                    Admin(
                        id=1,
                        username=settings.admin_username,
                        password_hash=password_hasher.hash(settings.admin_password),
                    )
                )
                try:
                    db.commit()
                except IntegrityError:
                    db.rollback()
                    if db.scalar(select(Admin.id).where(Admin.id == 1)) is None:
                        raise
    except SQLAlchemyError as exc:
        log_event(
            logging.ERROR,
            "database.startup_failed",
            **target,
            **db_failure(exc),
            duration_ms=round((monotonic() - started) * 1000),
        )
        raise
    finally:
        engine.dispose()
    log_event(logging.INFO, "database.ready", **target, duration_ms=round((monotonic() - started) * 1000))
