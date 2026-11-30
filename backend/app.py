import json
import logging
import re
import secrets
import uuid
from contextlib import asynccontextmanager
from datetime import date, datetime, time, timedelta
from html import escape
from pathlib import Path
from time import monotonic
from typing import Literal
from urllib.parse import urlsplit

from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from sqlalchemy import create_engine, delete, distinct, event, func, or_, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session as DBSession
from sqlalchemy.orm import sessionmaker
from starlette.middleware.trustedhost import TrustedHostMiddleware
from ua_parser import user_agent_parser

from backend.bootstrap import initialize_admin
from backend.config import MYSQL_CONNECT_ARGS, MYSQL_POOL_TIMEOUT, Settings
from backend.diagnostics import db_failure, db_target, log_event
from backend.models import Admin, Change, Link, LoginAttempt, Logo, QRCode, Session, Visit, now
from backend.qr import matrix, render, save_logo, validate_style
from backend.schemas import (
    Batch,
    DeleteRequest,
    LinkCreate,
    LinkData,
    Login,
    PasswordChange,
    QRCreate,
    QRStyle,
    Rebind,
)
from backend.security import check_origin, client_ip, digest, keyed, new_token, password_hasher, validate_url
from backend.site_config import footer_html


def iso(value):
    return value.isoformat(timespec="seconds") + "Z" if value else None


def link_status(link, at=None):
    at = at or now()
    if link.deleted:
        return "deleted"
    if not link.enabled:
        return "disabled"
    if link.starts_at and at < link.starts_at:
        return "scheduled"
    if link.expires_at and at >= link.expires_at:
        return "expired"
    if link.max_visits is not None and link.visit_count >= link.max_visits:
        return "exhausted"
    return "active"


def link_json(link, settings, bound_count=0):
    return {
        "id": link.id,
        "code": link.code,
        "title": link.title,
        "note": link.note,
        "target_url": link.target_url,
        "redirect_type": link.redirect_type,
        "enabled": link.enabled,
        "status": link_status(link),
        "starts_at": iso(link.starts_at),
        "expires_at": iso(link.expires_at),
        "max_visits": link.max_visits,
        "visit_count": link.visit_count,
        "created_at": iso(link.created_at),
        "updated_at": iso(link.updated_at),
        "short_url": f"{settings.public_base_url}/s/{link.code}",
        "bound_qr_count": bound_count,
    }


def qr_json(qr, settings, db):
    bound = db.get(Link, qr.link_id) if qr.link_id else None
    return {
        "id": qr.id,
        "code": qr.code,
        "kind": qr.kind,
        "title": qr.title,
        "note": qr.note,
        "content_type": qr.content_type,
        "content": qr.content,
        "link_id": qr.link_id,
        "link_title": bound.title if bound else None,
        "link_status": link_status(bound) if bound else None,
        "enabled": qr.enabled,
        "foreground": qr.foreground,
        "background": qr.background,
        "logo_id": qr.logo_id,
        "public_url": f"{settings.public_base_url}/q/{qr.code}" if qr.kind == "dynamic" else None,
        "created_at": iso(qr.created_at),
        "updated_at": iso(qr.updated_at),
    }


def code(length=8):
    return "".join(secrets.choice("abcdefghijklmnopqrstuvwxyz0123456789") for _ in range(length))


def audit(db, kind, identifier, action, before="", after=""):
    db.add(
        Change(
            entity_type=kind,
            entity_id=identifier,
            action=action,
            before_value=str(before),
            after_value=str(after),
        )
    )


def get_db(request: Request):
    with request.app.state.sessions() as db:
        yield db


def require_auth(request: Request, db: DBSession = Depends(get_db)):
    session = db.get(Session, digest(request.cookies.get("lf_session", "")))
    if session is None or session.expires_at <= now():
        raise HTTPException(401, "登录已过期，请重新登录")
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        check_origin(request)
        csrf = request.headers.get("x-csrf-token", "")
        if not secrets.compare_digest(digest(csrf), session.csrf_hash):
            raise HTTPException(403, "安全令牌无效，请刷新页面")
    return session


def existing_link(db, identifier, lock=False):
    query = select(Link).where(Link.id == identifier, Link.deleted.is_(False))
    obj = db.scalar(query.with_for_update() if lock else query)
    if obj is None:
        raise HTTPException(404, "链接不存在或已删除")
    return obj


def existing_qr(db, identifier, lock=False):
    query = select(QRCode).where(QRCode.id == identifier, QRCode.deleted.is_(False))
    obj = db.scalar(query.with_for_update() if lock else query)
    if obj is None:
        raise HTTPException(404, "二维码不存在或已删除")
    return obj


def check_logo(db, identifier, settings):
    if identifier and (
        not db.get(Logo, identifier)
        or not (Path(settings.data_dir) / "logos" / f"{identifier}.png").is_file()
    ):
        raise HTTPException(422, "Logo 不存在，请重新上传")


def qr_content(qr, settings):
    return f"{settings.public_base_url}/q/{qr.code}" if qr.kind == "dynamic" else qr.content


def check_qr(qr, db, settings):
    validate_style(qr.foreground, qr.background)
    check_logo(db, qr.logo_id, settings)
    matrix(qr_content(qr, settings), bool(qr.logo_id))


def add_qr(db, **kwargs):
    for _ in range(8):
        qr = QRCode(code=code(12), **kwargs)
        try:
            with db.begin_nested():
                db.add(qr)
                db.flush()
            return qr
        except IntegrityError:
            continue
    raise HTTPException(503, "短码生成繁忙，请重试")


def error_page(message, status, site_config=None):
    return HTMLResponse(
        f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <title>LinkFlow · 访问提示</title><style>body{{margin:0;background:#f4f7fa;font-family:system-ui;color:#173042;display:flex;flex-direction:column;min-height:100dvh}}main{{padding:36px;max-width:440px;margin:auto}}small{{color:#078775;letter-spacing:3px}}h1{{font-size:27px}}p{{line-height:1.8;color:#617184}}.registration{{display:flex;justify-content:center;flex-wrap:wrap;gap:12px 20px;padding:20px 24px;font-size:12px;color:#6b7e8e}}.registration a{{display:inline-flex;align-items:center;gap:6px;color:inherit;text-decoration:none;overflow-wrap:anywhere;max-width:100%;min-width:0}}.registration span{{min-width:0;overflow-wrap:anywhere}}.registration img{{flex-shrink:0;object-fit:contain}}</style>
    <main><small>LINKFLOW</small><h1>{escape(message)}</h1><p>请联系链接发布者确认最新访问方式。</p></main>{footer_html(site_config)}</html>""",
        status_code=status,
        headers={"Cache-Control": "no-store"},
    )


def create_app(settings: Settings | None = None, *, bootstrap_on_start: bool = True):
    settings = settings or Settings()
    settings.validate()
    url = make_url(settings.url)
    engine = create_engine(
        url,
        pool_pre_ping=True,
        pool_recycle=1800,
        pool_size=10,
        max_overflow=20,
        pool_timeout=MYSQL_POOL_TIMEOUT,
        connect_args=MYSQL_CONNECT_ARGS,
        hide_parameters=True,
        isolation_level="READ COMMITTED",
    )
    sessions = sessionmaker(engine, expire_on_commit=False)

    @event.listens_for(engine, "do_connect")
    def log_new_connection(dialect, _connection_record, connection_args, connection_options):
        started = monotonic()
        connection = dialect.connect(*connection_args, **connection_options)
        log_event(
            logging.INFO,
            "database.connection_opened",
            **db_target(url),
            duration_ms=round((monotonic() - started) * 1000),
        )
        return connection

    @asynccontextmanager
    async def lifespan(app):
        try:
            if bootstrap_on_start:
                try:
                    initialize_admin(settings)
                except SQLAlchemyError:
                    # Uvicorn prints lifespan exceptions. Keep driver text out of that output.
                    raise RuntimeError(
                        "LinkFlow database startup failed. See database.startup_failed."
                    ) from None
            yield
        finally:
            engine.dispose()

    app = FastAPI(
        title="LinkFlow API",
        version="1.0.0",
        lifespan=lifespan,
        docs_url="/api/docs" if settings.development else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if settings.development else None,
    )
    app.state.settings, app.state.engine, app.state.sessions = settings, engine, sessions
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.hosts)

    @app.middleware("http")
    async def headers(request, call_next):
        proxy_id = request.headers.get("x-request-id", "")
        trusted_peer = settings.nginx_internal and request.client and request.client.host == "127.0.0.1"
        request.state.request_id = (
            proxy_id if trusted_peer and re.fullmatch(r"[0-9a-f]{32}", proxy_id) else uuid.uuid4().hex
        )
        started = monotonic()
        request.state.started = started
        response = await call_next(request)
        duration_ms = round((monotonic() - started) * 1000)
        route = getattr(request.scope.get("route"), "path", None)
        auth_events = {
            "/api/v1/auth/login": "auth.login",
            "/api/v1/auth/logout": "auth.logout",
            "/api/v1/auth/password": "auth.password_change",
        }
        event = auth_events.get(route, "http.request") if request.method == "POST" else "http.request"
        if (
            route not in ("/api/v1/live", "/api/v1/health")
            or response.status_code != 200
            or duration_ms >= 1000
        ):
            fields = {}
            if event.startswith("auth."):
                fields["outcome"] = {
                    200: "success",
                    400: "rejected",
                    401: "invalid_credentials",
                    403: "forbidden",
                    422: "invalid_input",
                    429: "rate_limited",
                    503: "database_unavailable",
                }.get(response.status_code, "failed")
                if hasattr(request.state, "admin_id"):
                    fields["admin_id"] = request.state.admin_id
            log_event(
                logging.WARNING if response.status_code >= 500 else logging.INFO,
                event,
                request_id=request.state.request_id,
                method=request.method,
                route=route,
                status=response.status_code,
                duration_ms=duration_ms,
                client_ip=client_ip(request),
                **fields,
            )
        response.headers["X-Request-ID"] = request.state.request_id
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        return response

    @app.exception_handler(SQLAlchemyError)
    async def database_error(request, exc):
        log_event(
            logging.ERROR,
            "database.request_failed",
            request_id=request.state.request_id,
            route=getattr(request.scope.get("route"), "path", None),
            method=request.method,
            duration_ms=round((monotonic() - request.state.started) * 1000),
            pool_checked_out=engine.pool.checkedout(),
            pool_size=engine.pool.size(),
            **db_target(url),
            **db_failure(exc),
        )
        if request.url.path.startswith(("/s/", "/q/")):
            return error_page("服务暂时不可用", 503, settings.site_config)
        return JSONResponse({"detail": "数据库暂时不可用，请稍后重试"}, status_code=503)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        # Pydantic inputs can contain passwords: never echo them.
        messages = [f"{'.'.join(map(str, e['loc'][1:]))}: {e['msg']}" for e in exc.errors()]
        return JSONResponse({"detail": "；".join(messages)}, status_code=422)

    @app.get("/api/v1/live")
    async def live():
        # Check the API event loop without using a worker thread, session, or database connection.
        return {"status": "ok"}

    @app.get("/api/v1/health")
    def health(db: DBSession = Depends(get_db)):
        db.execute(text("SELECT 1"))
        return {"status": "ok", "version": "1.0.0"}

    @app.get("/api/v1/site-config")
    def site_configuration():
        return settings.site_config

    @app.post("/api/v1/auth/login")
    def login(data: Login, request: Request, db: DBSession = Depends(get_db)):
        check_origin(request)
        key = keyed(settings, "login:" + client_ip(request))
        since = now() - timedelta(minutes=15)
        count = db.scalar(
            select(func.count())
            .select_from(LoginAttempt)
            .where(LoginAttempt.client_key == key, LoginAttempt.created_at >= since)
        )
        if count >= 10:
            raise HTTPException(429, "尝试过于频繁，请 15 分钟后重试")
        admin = db.scalar(select(Admin).where(Admin.id == 1))
        try:
            valid = password_hasher.verify(admin.password_hash, data.password)
        except (VerificationError, InvalidHashError):
            valid = False
        if not valid or data.username != admin.username:
            db.add(LoginAttempt(client_key=key))
            db.execute(delete(LoginAttempt).where(LoginAttempt.created_at < since))
            db.commit()
            raise HTTPException(401, "账号或密码错误")
        token, csrf = new_token(), new_token()
        db.execute(delete(Session).where(Session.expires_at <= now()))
        db.add(
            Session(
                token_hash=digest(token),
                csrf_hash=digest(csrf),
                admin_id=admin.id,
                expires_at=now() + timedelta(hours=12),
            )
        )
        db.commit()
        request.state.admin_id = admin.id
        response = JSONResponse({"username": admin.username, "csrf_token": csrf})
        response.set_cookie(
            "lf_session",
            token,
            max_age=43200,
            httponly=True,
            secure=not settings.development,
            samesite="strict",
            path="/",
        )
        response.set_cookie(
            "lf_csrf",
            csrf,
            max_age=43200,
            httponly=False,
            secure=not settings.development,
            samesite="strict",
            path="/",
        )
        return response

    @app.get("/api/v1/auth/me")
    def me(session=Depends(require_auth), db: DBSession = Depends(get_db)):
        return {
            "username": db.get(Admin, session.admin_id).username,
            "public_base_url": settings.public_base_url,
        }

    @app.post("/api/v1/auth/logout")
    def logout(request: Request, session=Depends(require_auth), db: DBSession = Depends(get_db)):
        admin_id = session.admin_id
        db.delete(session)
        db.commit()
        request.state.admin_id = admin_id
        response = JSONResponse({"ok": True})
        response.delete_cookie("lf_session", path="/")
        response.delete_cookie("lf_csrf", path="/")
        return response

    @app.post("/api/v1/auth/password")
    def password(
        data: PasswordChange, request: Request, session=Depends(require_auth), db: DBSession = Depends(get_db)
    ):
        admin = db.scalar(select(Admin).where(Admin.id == session.admin_id).with_for_update())
        try:
            password_hasher.verify(admin.password_hash, data.current_password)
        except (VerificationError, InvalidHashError):
            raise HTTPException(400, "当前密码错误") from None
        admin.password_hash = password_hasher.hash(data.new_password)
        db.execute(delete(Session).where(Session.admin_id == admin.id))
        db.commit()
        request.state.admin_id = admin.id
        response = JSONResponse({"ok": True, "message": "密码已修改，请重新登录"})
        response.delete_cookie("lf_session", path="/")
        response.delete_cookie("lf_csrf", path="/")
        return response

    @app.get("/api/v1/links", dependencies=[Depends(require_auth)])
    def list_links(
        search: str = Query("", max_length=200),
        status: str = "",
        page: int = Query(1, ge=1),
        page_size: int = Query(20, ge=1, le=100),
        db: DBSession = Depends(get_db),
    ):
        query = select(Link).where(Link.deleted.is_(False))
        if search:
            query = query.where(
                or_(
                    *[
                        col.contains(search, autoescape=True)
                        for col in (Link.title, Link.code, Link.target_url, Link.note)
                    ]
                )
            )
        at = now()
        active = [
            Link.enabled.is_(True),
            or_(Link.starts_at.is_(None), Link.starts_at <= at),
            or_(Link.expires_at.is_(None), Link.expires_at > at),
            or_(Link.max_visits.is_(None), Link.visit_count < Link.max_visits),
        ]
        conditions = {
            "active": active,
            "disabled": [Link.enabled.is_(False)],
            "scheduled": [Link.enabled.is_(True), Link.starts_at > at],
            "expired": [
                Link.enabled.is_(True),
                or_(Link.starts_at.is_(None), Link.starts_at <= at),
                Link.expires_at <= at,
            ],
            "exhausted": [
                Link.enabled.is_(True),
                or_(Link.starts_at.is_(None), Link.starts_at <= at),
                or_(Link.expires_at.is_(None), Link.expires_at > at),
                Link.max_visits.is_not(None),
                Link.visit_count >= Link.max_visits,
            ],
        }
        if status:
            if status not in conditions:
                raise HTTPException(422, "未知链接状态")
            query = query.where(*conditions[status])
        total = db.scalar(select(func.count()).select_from(query.subquery()))
        links = db.scalars(
            query.order_by(Link.id.desc()).offset((page - 1) * page_size).limit(page_size)
        ).all()
        counts = dict(
            db.execute(
                select(QRCode.link_id, func.count())
                .where(QRCode.deleted.is_(False), QRCode.link_id.in_([link.id for link in links]))
                .group_by(QRCode.link_id)
            ).all()
        )
        return {
            "items": [link_json(link, settings, counts.get(link.id, 0)) for link in links],
            "total": total,
        }

    @app.post("/api/v1/links", status_code=201, dependencies=[Depends(require_auth)])
    def create_link(data: LinkCreate, db: DBSession = Depends(get_db)):
        validate_url(data.target_url, settings)
        values = data.model_dump(exclude={"code"})
        for _ in range(8):
            link = Link(code=data.code or code(), **values)
            try:
                with db.begin_nested():
                    db.add(link)
                    db.flush()
                break
            except IntegrityError:
                if data.code:
                    raise HTTPException(409, "短码已使用，删除后的短码也不能复用") from None
        else:
            raise HTTPException(503, "短码生成繁忙，请重试")
        qr = add_qr(
            db, kind="dynamic", title=data.title, link_id=link.id, foreground="#102a43", background="#ffffff"
        )
        audit(db, "link", link.id, "create", after=data.target_url)
        db.commit()
        return {**link_json(link, settings, 1), "default_qr_id": qr.id}

    @app.post("/api/v1/links/batch", dependencies=[Depends(require_auth)])
    def batch_links(data: Batch, db: DBSession = Depends(get_db)):
        ids = sorted(set(data.ids))
        links = db.scalars(
            select(Link).where(Link.id.in_(ids), Link.deleted.is_(False)).order_by(Link.id).with_for_update()
        ).all()
        if len(links) != len(ids):
            raise HTTPException(404, "部分链接已删除，请刷新列表")
        if data.action == "delete":
            affected = db.scalar(
                select(func.count())
                .select_from(QRCode)
                .where(QRCode.link_id.in_(ids), QRCode.deleted.is_(False))
            )
            if affected and not data.confirm_bound:
                raise HTTPException(
                    409,
                    {
                        "message": "删除将使关联二维码失效",
                        "affected_qrcodes": affected,
                        "requires_confirmation": True,
                    },
                )
        for link in links:
            if data.action == "delete":
                link.deleted = True
            else:
                link.enabled = data.action == "enable"
            audit(db, "link", link.id, data.action)
        db.commit()
        return {"changed": len(links)}

    @app.get("/api/v1/links/{identifier}", dependencies=[Depends(require_auth)])
    def get_link(identifier: int, db: DBSession = Depends(get_db)):
        link = existing_link(db, identifier)
        bound = db.scalars(
            select(QRCode).where(QRCode.link_id == identifier, QRCode.deleted.is_(False))
        ).all()
        return {
            **link_json(link, settings, len(bound)),
            "qrcodes": [qr_json(qr, settings, db) for qr in bound],
        }

    @app.put("/api/v1/links/{identifier}", dependencies=[Depends(require_auth)])
    def edit_link(identifier: int, data: LinkData, db: DBSession = Depends(get_db)):
        validate_url(data.target_url, settings)
        link = existing_link(db, identifier, lock=True)
        old = link.target_url
        for name, value in data.model_dump().items():
            setattr(link, name, value)
        audit(db, "link", link.id, "edit", old, link.target_url)
        db.commit()
        return link_json(link, settings)

    @app.delete("/api/v1/links/{identifier}", dependencies=[Depends(require_auth)])
    def delete_link(identifier: int, data: DeleteRequest, db: DBSession = Depends(get_db)):
        return batch_links(Batch(ids=[identifier], action="delete", confirm_bound=data.confirm_bound), db)

    @app.get("/api/v1/qrcodes", dependencies=[Depends(require_auth)])
    def list_qrs(
        search: str = Query("", max_length=200),
        kind: Literal["", "dynamic", "static"] = "",
        page: int = Query(1, ge=1),
        page_size: int = Query(20, ge=1, le=100),
        db: DBSession = Depends(get_db),
    ):
        query = select(QRCode).where(QRCode.deleted.is_(False))
        if kind:
            query = query.where(QRCode.kind == kind)
        if search:
            query = query.where(
                or_(
                    QRCode.title.contains(search, autoescape=True),
                    QRCode.note.contains(search, autoescape=True),
                    QRCode.code.contains(search, autoescape=True),
                )
            )
        total = db.scalar(select(func.count()).select_from(query.subquery()))
        items = db.scalars(
            query.order_by(QRCode.id.desc()).offset((page - 1) * page_size).limit(page_size)
        ).all()
        return {"items": [qr_json(qr, settings, db) for qr in items], "total": total}

    @app.post("/api/v1/qrcodes", status_code=201, dependencies=[Depends(require_auth)])
    def create_qr(data: QRCreate, db: DBSession = Depends(get_db)):
        if data.kind == "dynamic":
            existing_link(db, data.link_id, lock=True)
        elif data.content_type == "url":
            validate_url(data.content, settings, reject_local=False)
        validate_style(data.foreground, data.background)
        check_logo(db, data.logo_id, settings)
        # Capacity must be validated before committing the new record.
        matrix(
            data.content if data.kind == "static" else settings.public_base_url + "/q/" + "a" * 12,
            bool(data.logo_id),
        )
        qr = add_qr(db, **data.model_dump())
        audit(db, "qr", qr.id, "create", after=qr.link_id or "static")
        db.commit()
        return qr_json(qr, settings, db)

    @app.post("/api/v1/qrcodes/batch", dependencies=[Depends(require_auth)])
    def batch_qrs(data: Batch, db: DBSession = Depends(get_db)):
        ids = sorted(set(data.ids))
        items = db.scalars(
            select(QRCode)
            .where(QRCode.id.in_(ids), QRCode.deleted.is_(False))
            .order_by(QRCode.id)
            .with_for_update()
        ).all()
        if len(items) != len(ids):
            raise HTTPException(404, "部分二维码已删除，请刷新列表")
        if data.action != "delete" and any(qr.kind == "static" for qr in items):
            raise HTTPException(422, "静态二维码不支持启停；已下载的图片也不受后台删除影响")
        for qr in items:
            if data.action == "delete":
                qr.deleted = True
            else:
                qr.enabled = data.action == "enable"
            audit(db, "qr", qr.id, data.action)
        db.commit()
        return {"changed": len(items)}

    @app.get("/api/v1/qrcodes/{identifier}", dependencies=[Depends(require_auth)])
    def get_qr(identifier: int, db: DBSession = Depends(get_db)):
        return qr_json(existing_qr(db, identifier), settings, db)

    @app.put("/api/v1/qrcodes/{identifier}", dependencies=[Depends(require_auth)])
    def edit_qr(identifier: int, data: QRStyle, db: DBSession = Depends(get_db)):
        qr = existing_qr(db, identifier, lock=True)
        if qr.kind == "static" and not data.enabled:
            raise HTTPException(422, "静态二维码不支持停用")
        for name, value in data.model_dump().items():
            setattr(qr, name, value)
        check_qr(qr, db, settings)
        audit(db, "qr", qr.id, "style")
        db.commit()
        return qr_json(qr, settings, db)

    @app.post("/api/v1/qrcodes/{identifier}/binding", dependencies=[Depends(require_auth)])
    def rebind(identifier: int, data: Rebind, db: DBSession = Depends(get_db)):
        qr = existing_qr(db, identifier, lock=True)
        if qr.kind != "dynamic":
            raise HTTPException(422, "静态二维码不能修改内容或绑定链接")
        existing_link(db, data.link_id, lock=True)
        audit(db, "qr", qr.id, "rebind", qr.link_id, data.link_id)
        qr.link_id = data.link_id
        db.commit()
        return qr_json(qr, settings, db)

    @app.delete("/api/v1/qrcodes/{identifier}", dependencies=[Depends(require_auth)])
    def delete_qr(identifier: int, db: DBSession = Depends(get_db)):
        return batch_qrs(Batch(ids=[identifier], action="delete"), db)

    @app.get("/api/v1/qrcodes/{identifier}/image", dependencies=[Depends(require_auth)])
    def qr_image(
        identifier: int,
        fmt: Literal["png", "svg"] = "png",
        size: int = Query(1024, ge=512, le=2048),
        download: bool = False,
        db: DBSession = Depends(get_db),
    ):
        if size not in (512, 1024, 2048):
            raise HTTPException(422, "导出尺寸仅支持 512、1024、2048")
        qr = existing_qr(db, identifier)
        logo = Path(settings.data_dir) / "logos" / f"{qr.logo_id}.png" if qr.logo_id else None
        if logo and not logo.is_file():
            raise HTTPException(503, "Logo 文件缺失，请恢复文件备份或重新上传")
        body = render(qr_content(qr, settings), qr.foreground, qr.background, logo, fmt, size)
        return Response(
            body,
            media_type="image/png" if fmt == "png" else "image/svg+xml",
            headers={
                "Content-Disposition": f'{"attachment" if download else "inline"}; filename="linkflow-{qr.code}.{fmt}"',
                "Content-Security-Policy": "default-src 'none'; img-src data:; style-src 'none'; sandbox",
            },
        )

    @app.post("/api/v1/uploads/logo", status_code=201, dependencies=[Depends(require_auth)])
    def upload_logo(file: UploadFile = File(...), db: DBSession = Depends(get_db)):
        raw = file.file.read(2 * 1024 * 1024 + 1)
        identifier = uuid.uuid4().hex
        folder = Path(settings.data_dir) / "logos"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{identifier}.png"
        save_logo(raw, path)
        try:
            db.add(Logo(id=identifier))
            db.commit()
        except Exception:
            path.unlink(missing_ok=True)
            raise
        return {"id": identifier}

    @app.get("/api/v1/changes", dependencies=[Depends(require_auth)])
    def changes(entity_type: Literal["link", "qr"], entity_id: int, db: DBSession = Depends(get_db)):
        items = db.scalars(
            select(Change)
            .where(Change.entity_type == entity_type, Change.entity_id == entity_id)
            .order_by(Change.id.desc())
            .limit(100)
        ).all()
        return [
            {
                "id": item.id,
                "action": item.action,
                "before": item.before_value,
                "after": item.after_value,
                "created_at": iso(item.created_at),
            }
            for item in items
        ]

    @app.get("/api/v1/statistics", dependencies=[Depends(require_auth)])
    def statistics(
        start: date | None = None,
        end: date | None = None,
        link_id: int | None = Query(None, gt=0),
        qr_id: int | None = Query(None, gt=0),
        page: int = Query(1, ge=1),
        db: DBSession = Depends(get_db),
    ):
        today = (now() + timedelta(hours=8)).date()
        start, end = start or today - timedelta(days=29), end or today
        if start > end or (end - start).days > 366:
            raise HTTPException(422, "请选择不超过 367 天的有效日期范围")
        where = [
            Visit.visited_at >= datetime.combine(start, time.min) - timedelta(hours=8),
            Visit.visited_at < datetime.combine(end + timedelta(days=1), time.min) - timedelta(hours=8),
        ]
        if link_id:
            where.append(Visit.link_id == link_id)
        if qr_id:
            where.append(Visit.qr_id == qr_id)
        pv, uv = db.execute(select(func.count(), func.count(distinct(Visit.visitor_key))).where(*where)).one()
        day = func.date(func.convert_tz(Visit.visited_at, "+00:00", "+08:00"))
        trend = db.execute(
            select(day.label("day"), func.count(), func.count(distinct(Visit.visitor_key)))
            .where(*where)
            .group_by(day)
            .order_by(day)
        ).all()

        def distribution(column):
            return [
                {"name": name, "count": count}
                for name, count in db.execute(
                    select(column, func.count())
                    .where(*where)
                    .group_by(column)
                    .order_by(func.count().desc(), column)
                    .limit(10)
                )
            ]

        events = db.scalars(
            select(Visit)
            .where(*where)
            .order_by(Visit.visited_at.desc(), Visit.id.desc())
            .offset((page - 1) * 30)
            .limit(30)
        ).all()
        return {
            "pv": pv,
            "uv": uv,
            "start": str(start),
            "end": str(end),
            "total": pv,
            "link_count": db.scalar(select(func.count()).select_from(Link).where(Link.deleted.is_(False))),
            "qr_count": db.scalar(select(func.count()).select_from(QRCode).where(QRCode.deleted.is_(False))),
            "trend": [{"day": str(d), "pv": p, "uv": u} for d, p, u in trend],
            "sources": distribution(Visit.source),
            "browsers": distribution(Visit.browser),
            "systems": distribution(Visit.os),
            "devices": distribution(Visit.device),
            "events": [
                {
                    "id": v.id,
                    "link_id": v.link_id,
                    "qr_id": v.qr_id,
                    "visited_at": iso(v.visited_at),
                    "source": v.source,
                    "browser": v.browser,
                    "os": v.os,
                    "device": v.device,
                }
                for v in events
            ],
        }

    def resolve(request, db, short_code, is_qr):
        qr = None
        if is_qr:
            qr = db.scalar(select(QRCode).where(QRCode.code == short_code).with_for_update())
            if not qr or qr.kind != "dynamic":
                return error_page("二维码不存在", 404, settings.site_config)
            if qr.deleted or not qr.enabled:
                return error_page("二维码已停用或删除", 410, settings.site_config)
            link = db.scalar(select(Link).where(Link.id == qr.link_id).with_for_update())
        else:
            link = db.scalar(select(Link).where(Link.code == short_code).with_for_update())
        if not link:
            return error_page("链接不存在", 404, settings.site_config)
        status = link_status(link)
        if status != "active":
            messages = {
                "deleted": "链接已删除",
                "disabled": "链接已停用",
                "scheduled": "链接尚未生效",
                "expired": "链接已到期",
                "exhausted": "访问次数已用完",
            }
            return error_page(messages[status], 403 if status == "scheduled" else 410, settings.site_config)
        if request.method == "GET":
            ua = request.headers.get("user-agent", "")[:1024]
            parsed = user_agent_parser.Parse(ua)
            browser = "微信" if "micromessenger" in ua.lower() else parsed["user_agent"]["family"]
            source = "直接访问或未知"
            try:
                host = urlsplit(request.headers.get("referer", "")).hostname
                if host:
                    source = host[:255]
            except ValueError:
                pass
            lower = ua.lower()
            device = (
                "平板"
                if "ipad" in lower or ("android" in lower and "mobile" not in lower)
                else ("手机" if "mobile" in lower or "iphone" in lower else "电脑或其他")
            )
            link.visit_count += 1
            db.add(
                Visit(
                    link_id=link.id,
                    qr_id=qr.id if qr else None,
                    visitor_key=keyed(
                        settings, "visitor:" + json.dumps([client_ip(request), ua], ensure_ascii=False)
                    ),
                    source=source,
                    browser=browser[:80],
                    os=parsed["os"]["family"][:80],
                    device=device,
                )
            )
            db.commit()
        return RedirectResponse(
            link.target_url, status_code=link.redirect_type, headers={"Cache-Control": "no-store"}
        )

    @app.api_route("/s/{short_code}", methods=["GET", "HEAD"])
    def short_redirect(short_code: str, request: Request, db: DBSession = Depends(get_db)):
        if len(short_code) > 64:
            return error_page("链接不存在", 404, settings.site_config)
        return resolve(request, db, short_code, False)

    @app.api_route("/q/{short_code}", methods=["GET", "HEAD"])
    def qr_redirect(short_code: str, request: Request, db: DBSession = Depends(get_db)):
        if len(short_code) > 64:
            return error_page("二维码不存在", 404, settings.site_config)
        return resolve(request, db, short_code, True)

    return app


def create_container_app():
    """The container launcher already migrated the schema and initialized the admin."""
    return create_app(bootstrap_on_start=False)
