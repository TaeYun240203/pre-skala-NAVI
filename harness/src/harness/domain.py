"""Trigger bodies (C §3.3-§3.5) and the per-turn context handed to the worker."""

import json
import math
from datetime import timedelta, timezone
from typing import Annotated, Literal, assert_never

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, JsonValue, TypeAdapter, field_validator, model_validator

KST = timezone(timedelta(hours=9))


class _Body(BaseModel):
    # strict: JSON types must match exactly ("128" is not a message_id); extra: unknown fields are kept.
    model_config = ConfigDict(extra="allow", strict=True, frozen=True)


class ChatTrigger(_Body):
    type: Literal["chat"]
    message_id: int
    text: str
    at: AwareDatetime
    source: Literal["typed", "button"] = "typed"
    reply_to: int | None = None

    @field_validator("source", mode="before")
    @classmethod
    def _null_source_is_typed(cls, value: object) -> object:
        return "typed" if value is None else value


class When(_Body):
    start: AwareDatetime
    end: AwareDatetime


class AomTrigger(_Body):
    type: Literal["aom"]
    event_id: str
    kind: Literal["state", "event"]
    when: When
    context: dict[str, JsonValue]
    category: str | None = None
    current_state: str | None = None
    reason: str | None = None
    prompt: str | None = None
    location: dict[str, JsonValue] | None = None


class ScheduleTrigger(_Body):
    type: Literal["schedule"]
    schedule_id: str
    fired_at: AwareDatetime


class MailTrigger(_Body):
    type: Literal["mail"]
    message_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")
    thread_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,128}$")
    sender: str = Field(default="", alias="from", max_length=320)
    subject: str = Field(default="", max_length=300)
    snippet: str = Field(default="", max_length=500)
    received_at: AwareDatetime


class VoiceTrigger(_Body):
    """What was said right after the wake word ("NAVI야"); AOM sends it without its LLM gate."""

    type: Literal["voice"]
    utterance_id: str
    text: str
    at: AwareDatetime
    speaker: str | None = None


class WatchTrigger(_Body):
    """The harness's own check: a calendar event with a place starts soon; `stage` is early (~1 h) or soon (~20 min)."""

    type: Literal["watch"]
    event_id: str
    title: str
    start: AwareDatetime
    place: str
    stage: Literal["early", "soon"]
    checked_at: AwareDatetime


TriggerBody = Annotated[ChatTrigger | AomTrigger | ScheduleTrigger | VoiceTrigger | MailTrigger | WatchTrigger, Field(discriminator="type")]
TRIGGER_BODY: TypeAdapter[ChatTrigger | AomTrigger | ScheduleTrigger | VoiceTrigger | MailTrigger | WatchTrigger] = TypeAdapter(TriggerBody)


def _finite(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("numbers must be finite")
    return value


def _reject_constant(name: str) -> float:
    raise ValueError(f"{name} is not allowed")


def storable_json(raw: bytes) -> JsonValue:
    """Decode a body Postgres jsonb can store: finite numbers, no NUL in any string or key."""
    data = json.loads(raw, parse_float=_finite, parse_constant=_reject_constant)
    pending = [data]
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            pending.extend(item.keys())
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
        elif isinstance(item, str) and "\x00" in item:
            raise ValueError("NUL characters are not allowed")
    return data


def format_time(value: AwareDatetime) -> str:
    """BS §1.2 form in +09:00, e.g. 2026-11-29T07:00:00.000+09:00."""
    return value.astimezone(KST).isoformat(timespec="milliseconds")


def source_key(body: ChatTrigger | AomTrigger | ScheduleTrigger | VoiceTrigger | MailTrigger | WatchTrigger) -> str:
    """Dedupe key within (user_id, type), C §5.2."""
    match body:
        case ChatTrigger():
            return str(body.message_id)
        case AomTrigger():
            return body.event_id
        case ScheduleTrigger():
            return body.schedule_id + "|" + format_time(body.fired_at)
        case VoiceTrigger():
            return body.utterance_id
        case MailTrigger():
            return body.message_id
        case WatchTrigger():
            return f"{body.event_id}|{format_time(body.start)}|{body.stage}"
        case unreachable:
            assert_never(unreachable)


class TurnContext(BaseModel):
    """One turn: the frozen batch of triggers the worker opened run_id for."""

    model_config = ConfigDict(frozen=True)

    user_id: str
    run_id: str
    anchor_trigger_id: str
    trigger_ids: tuple[str, ...]
    triggers: tuple[TriggerBody, ...]

    @model_validator(mode="after")
    def _batch_is_consistent(self) -> "TurnContext":
        if len(self.triggers) != len(self.trigger_ids) or self.anchor_trigger_id not in self.trigger_ids:
            raise ValueError("triggers must align with trigger_ids and include the anchor")
        return self
