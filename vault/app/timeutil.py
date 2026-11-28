from datetime import datetime, timedelta, timezone

_KST = timezone(timedelta(hours=9))


def now() -> datetime:
    at = datetime.now(_KST)
    return at.replace(microsecond=at.microsecond // 1000 * 1000)


def format_at(at: datetime) -> str:
    return at.astimezone(_KST).isoformat(timespec="milliseconds")


def parse_at(value: str) -> datetime:
    at = datetime.fromisoformat(value)
    if at.tzinfo is None:
        raise ValueError("시각에 시간대를 포함해 주세요.")
    return at
