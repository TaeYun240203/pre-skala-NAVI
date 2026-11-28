from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))


def now() -> datetime:
    current = datetime.now(KST)
    return current.replace(microsecond=current.microsecond // 1000 * 1000)


def format_at(value: datetime) -> str:
    return value.astimezone(KST).isoformat(timespec="milliseconds")


def parse_at(text: str) -> datetime:
    value = datetime.fromisoformat(text)
    if value.tzinfo is None:
        raise ValueError("시각에 시간대가 붙어 있지 않다")
    return value
