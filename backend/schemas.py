from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Login(StrictModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class PasswordChange(StrictModel):
    current_password: str = Field(max_length=256)
    new_password: str = Field(min_length=12, max_length=256)


class LinkData(StrictModel):
    title: str = Field(min_length=1, max_length=120)
    note: str = Field(default="", max_length=2000)
    target_url: str = Field(min_length=1, max_length=4096)
    redirect_type: Literal[302, 307] = 302
    enabled: bool = True
    starts_at: datetime | None = None
    expires_at: datetime | None = None
    max_visits: int | None = Field(default=None, ge=1, le=10**12)

    @field_validator("starts_at", "expires_at")
    @classmethod
    def utc(cls, value):
        if value is not None:
            if value.tzinfo is None:
                raise ValueError("时间必须包含时区")
            return value.astimezone(UTC).replace(tzinfo=None)
        return value

    @field_validator("title")
    @classmethod
    def title_not_blank(cls, value):
        if not value.strip():
            raise ValueError("标题不能为空")
        return value.strip()

    @model_validator(mode="after")
    def times(self):
        if self.starts_at and self.expires_at and self.starts_at >= self.expires_at:
            raise ValueError("到期时间必须晚于开始时间")
        return self


class LinkCreate(LinkData):
    code: str | None = Field(default=None, pattern=r"^[a-z0-9_-]{3,64}$")


class QRStyle(StrictModel):
    title: str = Field(min_length=1, max_length=120)
    note: str = Field(default="", max_length=2000)
    foreground: str = Field(default="#102a43", pattern=r"^#[0-9a-fA-F]{6}$")
    background: str = Field(default="#ffffff", pattern=r"^#[0-9a-fA-F]{6}$")
    logo_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    enabled: bool = True

    @field_validator("title")
    @classmethod
    def title_not_blank(cls, value):
        if not value.strip():
            raise ValueError("标题不能为空")
        return value.strip()


class QRCreate(QRStyle):
    kind: Literal["dynamic", "static"] = "dynamic"
    link_id: int | None = Field(default=None, gt=0)
    content_type: Literal["url", "text"] = "url"
    content: str | None = Field(default=None, min_length=1, max_length=4096)

    @model_validator(mode="after")
    def shape(self):
        if self.kind == "static" and not self.enabled:
            raise ValueError("静态二维码不支持停用")
        if self.kind == "dynamic" and (self.link_id is None or self.content is not None):
            raise ValueError("动态二维码必须绑定链接，不能直接设置内容")
        if self.kind == "static" and (self.link_id is not None or self.content is None):
            raise ValueError("静态二维码必须设置固定内容，不能绑定链接")
        return self


class Rebind(StrictModel):
    link_id: int = Field(gt=0)


class Batch(StrictModel):
    ids: list[int] = Field(min_length=1, max_length=200)
    action: Literal["enable", "disable", "delete"]
    confirm_bound: bool = False


class DeleteRequest(StrictModel):
    confirm_bound: bool = False
