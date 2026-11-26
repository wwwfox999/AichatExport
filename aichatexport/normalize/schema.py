"""标准 JSONL schema（方案书 4.2 / 4.3）。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..harvest.adapters.base import normalize_ts

Role = Literal["user", "assistant", "system", "tool"]
ContentType = Literal["text", "markdown", "code", "image", "file", "card", "mixed"]


class Ref(BaseModel):
    model_config = ConfigDict(extra="allow")
    type: str = "url"
    url: str = ""


class Attachment(BaseModel):
    model_config = ConfigDict(extra="allow")
    schema_version: str = "1.0"
    source: str = ""
    conv_id: str
    msg_id: str = ""
    att_id: str
    kind: str = "file"
    name: str = ""
    url: str = ""
    local_path: str | None = None
    sha256: str | None = None
    collect_method: str = ""


class Message(BaseModel):
    model_config = ConfigDict(extra="allow")
    schema_version: str = "1.0"
    source: str
    conv_id: str
    msg_id: str
    parent_id: str | None = None
    role: Role
    content_type: ContentType = "text"
    content: str = ""
    content_md: str = ""
    ts: int | None = None
    seq: int = 0
    refs: list[Ref] = Field(default_factory=list)
    attachments: list[Attachment] = Field(default_factory=list)
    edited: bool = False
    collect_method: str = ""
    msg_id_synthetic: bool = False
    ts_estimated: bool = False
    raw: dict[str, Any] = Field(default_factory=dict)

    @field_validator("ts", mode="before")
    @classmethod
    def _ts(cls, value: Any) -> int | None:
        return normalize_ts(value)

    @field_validator("content_type", mode="before")
    @classmethod
    def _ctype(cls, value: Any) -> str:
        text = str(value or "text").lower()
        allowed = {"text", "markdown", "code", "image", "file", "card", "mixed"}
        return text if text in allowed else "text"

    @field_validator("seq", mode="before")
    @classmethod
    def _seq(cls, value: Any) -> int:
        try:
            return max(0, int(value))
        except (TypeError, ValueError):
            return 0


class Conversation(BaseModel):
    model_config = ConfigDict(extra="allow")
    schema_version: str = "1.0"
    source: str
    conv_id: str
    title: str = "未命名会话"
    created_at: int | None = None
    updated_at: int | None = None
    message_count: int | None = None
    model: str | None = None
    is_deleted: bool = False
    collect_method: str = ""
    collect_at: int | None = None
    partial: bool = False
    sources: list[str] = Field(default_factory=list)
    raw: dict[str, Any] = Field(default_factory=dict)

    @field_validator("created_at", "updated_at", "collect_at", mode="before")
    @classmethod
    def _ts(cls, value: Any) -> int | None:
        return normalize_ts(value)


class NormalizeReport(BaseModel):
    products: dict[str, dict[str, int]] = Field(default_factory=dict)
    conversations: int = 0
    messages: int = 0
    attachments: int = 0
    dropped: int = 0
    warnings: list[str] = Field(default_factory=list)
    output: str = ""
