"""Local-only routes, included by `create_app` only when `HARNESS_DEV_ROUTES=1` (dev/demo.py)."""

from datetime import datetime

from fastapi import APIRouter, HTTPException, Request

from harness.domain import format_time

router = APIRouter()


@router.post("/harness/dev/tick")
async def dev_tick(request: Request, now: datetime) -> dict:
    """Run one schedule clock tick as if the time were `now` (ISO 8601 with offset)."""
    if now.tzinfo is None:
        raise HTTPException(422, "now must carry a UTC offset")
    clock = getattr(request.app.state, "schedule_clock", None)
    if clock is None:
        raise HTTPException(503, "The schedule clock is not running")
    fired = await clock.tick(now)
    return {"now": format_time(now), "fired": [{"user_id": user_id, "trigger_id": trigger_id} for user_id, trigger_id in fired]}
