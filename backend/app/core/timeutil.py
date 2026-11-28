"""Time helpers. Storage is UTC; legal day boundaries are Israel local time."""
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

ISRAEL_TZ = ZoneInfo("Asia/Jerusalem")


def utcnow() -> datetime:
    """Aware current UTC time."""
    return datetime.now(timezone.utc)


def as_utc(value: datetime) -> datetime:
    """Interpret naive datetimes as UTC and convert aware ones to UTC."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def israel_date(value: datetime) -> date:
    return as_utc(value).astimezone(ISRAEL_TZ).date()


def days_until(value: datetime) -> int:
    """Calendar days from today until ``value``, counted in Israel local time."""
    return (israel_date(value) - utcnow().astimezone(ISRAEL_TZ).date()).days
