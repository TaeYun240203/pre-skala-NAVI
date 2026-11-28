"""Typed input boundaries and stored messages for fake chat."""

from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

Button = Annotated[str, StringConstraints(min_length=1, max_length=20)]


class SendChat(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    text: str = Field(min_length=1, max_length=2000)
    buttons: list[Button] = Field(default_factory=list, max_length=4)
    kind: Literal["reply", "proactive"] = "reply"
    notify: Literal["alert", "silent"] = "alert"
    panel: Literal["terminal", "monitor", "location"] | None = None
    dedupe_key: str | None = Field(default=None, min_length=1, max_length=100)
    trigger_id: str | None = None


class SetNaviState(BaseModel):
    model_config = ConfigDict(extra="forbid")
    state: Literal["idle", "listening", "thinking", "weighing", "working", "waiting", "success", "needs_input", "error"]


class ReadChat(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    limit: int = 20
    before: int | None = None
    query: str | None = None
    kind: Literal["reply", "proactive"] | None = None
    from_at: AwareDatetime | None = None
    to_at: AwareDatetime | None = None


class UserMessage(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    user_id: str = Field(min_length=1)
    text: str = Field(min_length=1, max_length=2000)
    source: Literal["typed", "button"] = "typed"
    reply_to: int | None = None
    at: AwareDatetime | None = None


class Message(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: int
    role: Literal["user", "agent"]
    text: str
    at: str
    kind: Literal["reply", "proactive"] | None = None
    source: Literal["typed", "button"] | None = None
    reply_to: int | None = None
    buttons: list[str] | None = None
    notify: Literal["alert", "silent"] | None = None
    panel: Literal["terminal", "monitor", "location"] | None = None
    dedupe_key: str | None = None
    trigger_id: str | None = None
