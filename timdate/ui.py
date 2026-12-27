"""Telegram-sized screens shared by the real adapter and the offline demo."""

from dataclasses import dataclass, field
from datetime import datetime
from html import escape
from zoneinfo import ZoneInfo

from .config import ALL_INSTITUTES, Campus
from .model import CHOICES, ICONS, Card

SQUADS_URL = "https://www.timacad.ru/stati/studencheskie-otriady-timiriazevki"
STATUS = {
    "pending": "На проверке",
    "active": "Опубликовано",
    "declined": "Нужны правки",
    "hidden": "Скрыто",
}
DAYS = {"1": "Сегодня", "7": "Ближайшие 7 дней", "30": "Ближайшие 30 дней"}


@dataclass(frozen=True)
class Button:
    text: str
    action: str = ""
    style: str | None = None
    url: str = ""


@dataclass
class Screen:
    text: str
    rows: list[list[Button]] = field(default_factory=list)
    prompt: str = ""
    notice: str = ""
    calendar: str = ""


HOME = Button("⌂ Меню", "home")
BACK = Button("‹ Назад", "back")


def grid(buttons: list[Button], width: int = 2) -> list[list[Button]]:
    return [buttons[i : i + width] for i in range(0, len(buttons), width)]


def short(value: str, limit: int = 36) -> str:
    return value if len(value) <= limit else value[: limit - 1].rstrip() + "…"


def choices(name: str, campus: Campus) -> tuple[str, ...]:
    if name == "institute":
        return ALL_INSTITUTES, *campus.institutes
    if name == "days":
        return tuple(DAYS)
    return CHOICES[name]


def describe(card: Card, campus: Campus, zone: ZoneInfo, team: str = "") -> str:
    institute = campus.institutes.get(card.institute, card.institute)
    lines = [f"{ICONS[card.kind]} <b>{escape(card.title)}</b>"]
    if card.starts:
        stamp = datetime.fromtimestamp(card.starts, zone)
        lines.append(f"<b>{stamp:%d.%m.%Y · %H:%M}</b> {escape(stamp.tzname() or '')}")
    if team:
        lines.append("Отряд «" + escape(team) + "»")
    lines += [
        "",
        escape(card.body),
        "",
        f"📍 {escape(card.mode)}" + (f" · {escape(card.venue)}" if card.venue else ""),
        f"🎓 {escape(institute)} · {escape(card.audience)}",
        f"🌱 {escape(card.direction)} · {escape(card.vibe)}",
    ]
    if card.track:
        lines.append(f"🎧 {escape(card.track)}")
    return "\n".join(lines)
