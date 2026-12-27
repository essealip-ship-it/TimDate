"""A single RFC 5545 event, with no external calendar service or attendee information."""

from datetime import UTC, datetime

from .db import Entry
from .model import Problem


def _text(value: str) -> str:
    return (
        value.replace("\\", "\\\\")
        .replace(",", "\\,")
        .replace(";", "\\;")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
        .replace("\n", "\\n")
    )


def _fold(line: str) -> str:
    # Each physical line may occupy up to 75 UTF-8 bytes, including continuation space.
    parts: list[str] = []
    chunk = bytearray()
    for char in line:
        raw = char.encode("utf-8")
        if len(chunk) + len(raw) > 75:
            parts.append(chunk.decode())
            chunk = bytearray(b" ")
        chunk.extend(raw)
    parts.append(chunk.decode())
    return "\r\n".join(parts)


def event_file(item: Entry, now: datetime) -> str:
    card = item.card
    if not item.public(now) or card.kind != "event" or card.starts is None:
        raise Problem("Добавить в календарь можно только предстоящие события.")
    start = datetime.fromtimestamp(card.starts, UTC)
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//TimDate//Campus Events//RU",
        "BEGIN:VEVENT",
        f"UID:{item.code}@timdate.local",
        f"SEQUENCE:{item.revision}",
        f"DTSTAMP:{now.astimezone(UTC):%Y%m%dT%H%M%SZ}",
        f"DTSTART:{start:%Y%m%dT%H%M%SZ}",
        "SUMMARY:" + _text(card.title),
        "LOCATION:" + _text(card.venue or card.mode),
        "DESCRIPTION:" + _text(card.body),
        "END:VEVENT",
        "END:VCALENDAR",
    ]
    return "\r\n".join(map(_fold, lines)) + "\r\n"
