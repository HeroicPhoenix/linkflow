"""Configuration is explicit: deployment values belong in docker-compose.yml."""

import os
import re
from dataclasses import dataclass, field
from ipaddress import ip_network
from pathlib import Path
from urllib.parse import urlsplit

from sqlalchemy import URL

from backend.site_config import public_site_config

MYSQL_CONNECT_ARGS = {"connect_timeout": 5, "read_timeout": 5, "write_timeout": 5}
MYSQL_POOL_TIMEOUT = 5


@dataclass
class Settings:
    db_host: str = field(default_factory=lambda: os.getenv("DB_HOST", ""))
    db_port: int = field(default_factory=lambda: int(os.getenv("DB_PORT", "3306")))
    db_name: str = field(default_factory=lambda: os.getenv("DB_NAME", "linkflow"))
    db_user: str = field(default_factory=lambda: os.getenv("DB_USER", "linkflow"))
    db_password: str = field(default_factory=lambda: os.getenv("DB_PASSWORD", ""))
    public_base_url: str = field(default_factory=lambda: os.getenv("PUBLIC_BASE_URL", ""))
    admin_username: str = field(default_factory=lambda: os.getenv("ADMIN_USERNAME", "admin"))
    admin_password: str = field(default_factory=lambda: os.getenv("ADMIN_PASSWORD", ""))
    app_secret: str = field(default_factory=lambda: os.getenv("APP_SECRET", ""))
    allowed_hosts: str = field(default_factory=lambda: os.getenv("ALLOWED_HOSTS", "localhost,127.0.0.1"))
    trusted_proxy_cidrs: str = field(default_factory=lambda: os.getenv("TRUSTED_PROXY_CIDRS", ""))
    data_dir: str = field(default_factory=lambda: os.getenv("DATA_DIR", "/app/data"))
    development: bool = field(default_factory=lambda: os.getenv("DEVELOPMENT", "false").lower() == "true")
    nginx_internal: bool = field(
        default_factory=lambda: os.getenv("NGINX_INTERNAL", "false").lower() == "true"
    )
    # Only tests may provide a URL; no automatic SQLite fallback exists.
    database_url: str | None = None
    site_config: dict = field(default_factory=public_site_config)

    @property
    def hosts(self):
        return [s.strip().lower() for s in self.allowed_hosts.split(",") if s.strip()]

    @property
    def proxies(self):
        return [ip_network(s.strip(), strict=False) for s in self.trusted_proxy_cidrs.split(",") if s.strip()]

    @property
    def url(self):
        return self.database_url or URL.create(
            "mysql+pymysql",
            username=self.db_user,
            password=self.db_password,
            host=self.db_host,
            port=self.db_port,
            database=self.db_name,
            query={"charset": "utf8mb4"},
        )

    def validate(self):
        for key, value in {"APP_SECRET": self.app_secret, "ADMIN_PASSWORD": self.admin_password}.items():
            if not value or "CHANGE_ME" in value or value.lower().startswith("replace"):
                raise ValueError(f"{key} must be configured")
        if len(self.app_secret) < 32 or len(self.admin_password) < 12:
            raise ValueError("APP_SECRET requires 32 characters; ADMIN_PASSWORD requires 12")
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", self.admin_username):
            raise ValueError("Invalid ADMIN_USERNAME")
        if not self.database_url and (
            not self.db_host or not self.db_password or "CHANGE_ME" in self.db_password
        ):
            raise ValueError("Configure DB_HOST and DB_PASSWORD")
        parts = urlsplit(self.public_base_url)
        if (
            parts.scheme not in ({"http", "https"} if self.development else {"https"})
            or not parts.hostname
            or parts.username
            or parts.password
            or parts.path not in ("", "/")
            or parts.query
            or parts.fragment
        ):
            raise ValueError("PUBLIC_BASE_URL must be an HTTPS origin without path")
        self.public_base_url = self.public_base_url.rstrip("/")
        if not self.hosts or any(not re.fullmatch(r"[a-z0-9.-]+", h) for h in self.hosts):
            raise ValueError("ALLOWED_HOSTS must contain exact hostnames or IPv4 addresses")
        if parts.hostname.lower() not in self.hosts:
            raise ValueError("PUBLIC_BASE_URL hostname must be in ALLOWED_HOSTS")
        for network in self.proxies:
            if network.prefixlen == 0:
                raise ValueError("Do not trust all proxies")
        Path(self.data_dir).mkdir(parents=True, exist_ok=True)
