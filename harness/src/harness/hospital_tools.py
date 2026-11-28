"""Hospital request reminders put on the calendar right away, not confirmed clinic bookings."""

from collections.abc import Awaitable, Callable
from contextlib import nullcontext
from datetime import date, datetime, time, timedelta
from functools import partial
from uuid import uuid4

import asyncpg
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from harness.adapters.mcp import ToolResult
from harness.config import Settings
from harness.domain import KST
from harness.hospital_search import Clinic, ClockText, SearchUnavailable, WEEKDAYS, search_clinics
from harness.tools import ToolRegistry, ToolSpec, TurnContextLike

OFFER_BUTTON = "다른 시간"
BUTTONS = ["취소", OFFER_BUTTON]
Search = Callable[[str, str, str, date], Awaitable[list[Clinic]]]


class Find(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)
    patient: str = Field(min_length=1, max_length=40, pattern=r"^[^\x00]+$")
    symptom: str = Field(min_length=1, max_length=60, pattern=r"^[^\x00]+$")
    department: str = Field(min_length=1, max_length=80)
    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    address: str = Field(min_length=1, max_length=500)
    preferred_time: ClockText | None = None
    not_before: ClockText | None = None
    exclude_clinics: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("date")
    @classmethod
    def valid_date(cls, value: str) -> str:
        date.fromisoformat(value)
        return value


def choose_slot(clinic: Clinic, args: Find, now: datetime) -> datetime | None:
    """Choose a full 30-minute slot, respecting hours, lunch and the lower bound."""
    day = date.fromisoformat(args.date)

    def at(value: str) -> datetime:
        return datetime.combine(day, time.fromisoformat(value), KST)

    lower = max(at(args.not_before or "00:00"), now.astimezone(KST))
    hours, lunch = clinic.hours_for_that_weekday, clinic.lunch_break

    def fits(start: datetime) -> bool:
        end = start + timedelta(minutes=30)
        return (start >= lower and end.date() == day
                and (hours is None or (start >= at(hours.open) and end <= at(hours.close)))
                and (lunch is None or end <= at(lunch.open) or start >= at(lunch.close)))

    preferred = at(args.preferred_time or "13:00")
    if (args.preferred_time or hours is None) and fits(preferred):
        return preferred
    candidate = max(lower, at("10:00"), at(hours.open) + timedelta(hours=1) if hours else at("13:00"))
    candidate = candidate.replace(minute=0, second=0, microsecond=0) + (timedelta(hours=1) if candidate.minute or candidate.second or candidate.microsecond else timedelta())
    while candidate.date() == day:
        if fits(candidate):
            return candidate
        candidate += timedelta(hours=1)
    return None


def register(registry: ToolRegistry, *, pool: asyncpg.Pool, settings: Settings, clock: Callable[[], datetime], search: Search | None = None) -> None:
    """Inject a source-backed search callable; journal effects with their stored results."""
    find_clinics = search or partial(search_clinics, settings=settings)

    async def prepare(ctx: TurnContextLike, args: dict) -> ToolResult | tuple[Find, Clinic, datetime]:
        try:
            request = Find.model_validate(args)
        except ValidationError as error:
            return ToolResult(is_error=True, text=f"bad_argument: {error}")
        if date.fromisoformat(request.date) < clock().astimezone(KST).date():
            return ToolResult(is_error=True, text="bad_argument: date must not be in the past in KST")
        try:
            clinics = await find_clinics(request.address, request.department, request.symptom, date.fromisoformat(request.date))
        except SearchUnavailable as error:
            return ToolResult(is_error=True, text=f"hospital_search_unavailable: {error}")
        for clinic in clinics[:3]:
            if clinic.name in request.exclude_clinics:
                continue
            start = choose_slot(clinic, request, clock())
            if start is not None:
                return request, clinic, start
        return ToolResult(is_error=True, text="no_clinic_slot: No suitable clinic/time found; ask for another date or address")

    async def hospital_find(ctx: TurnContextLike, args: dict, *, conn=None, prepared=None) -> ToolResult:
        if prepared is None:
            prepared = await prepare(ctx, args)
        if isinstance(prepared, ToolResult):
            return prepared
        request, clinic, start = prepared
        end = start + timedelta(minutes=30)
        offer_id = "h_" + uuid4().hex
        async with (pool.acquire() if conn is None else nullcontext(conn)) as connection:
            await connection.execute(
                """INSERT INTO harness.hospital_offers
                   (offer_id,user_id,trigger_id,patient,symptom,department,clinic,start_at,end_at)
                   VALUES ($1,$2,$3,$4,$5,$6,$7::jsonb,$8,$9)""",
                offer_id, ctx.user_id, ctx.anchor_trigger_id, request.patient, request.symptom,
                request.department, clinic.model_dump_json(), start, end,
            )
        weekday = WEEKDAYS[start.weekday()]
        message = (f"{start.month}월 {start.day}일 {weekday} {start.hour}시 {start.minute:02d}분, {clinic.name}({clinic.phone})"
                   " 예약 요청을 캘린더에 넣어 뒀어요. 병원에 전화해 예약을 확정해 주세요.")
        if clinic.hours_for_that_weekday is None:
            message += " 진료시간은 확인이 필요해요."
        calendar_args = {
            "title": f"[예약 요청] {clinic.name} · {request.patient} {request.symptom}",
            "start": start.isoformat(), "end": end.isoformat(), "all_day": False, "location": clinic.address,
            "description": f"전화: {clinic.phone}\n병원에 전화해 예약을 확정해 주세요\n출처: {clinic.source_url}",
        }
        return ToolResult(data={"offer_id": offer_id, "clinic": clinic.model_dump(), "start": start.isoformat(),
                                "end": end.isoformat(), "weekday": weekday, "hours_unknown": clinic.hours_for_that_weekday is None,
                                "calendar_create_event": calendar_args, "text": message, "buttons": BUTTONS})

    registry.extend([
        ToolSpec("hospital_find", "Find a nearby clinic and save a 30-minute request slot. date=YYYY-MM-DD; preferred_time/not_before=HH:MM KST. For another option advance not_before or exclude clinic names. Then call calendar_create_event with the returned calendar_create_event arguments verbatim; only after calendar success send the returned text with its buttons.",
                 Find.model_json_schema(), hospital_find, journal=True, prepare=prepare),
    ])
