from datetime import datetime, timezone

UTC = timezone.utc


def get_now() -> datetime:
    """Return the current time as a timezone-aware UTC datetime.

    Routes and services receive time through this dependency so tests can
    override it deterministically.
    """
    return datetime.now(UTC)


def to_utc(value: datetime) -> datetime:
    """Normalize an aware datetime to UTC, rejecting naive values."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Timestamps must be timezone-aware")
    return value.astimezone(UTC)
