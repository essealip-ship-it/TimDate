"""Справочники и проверка карточек. В каталоге нет анкет людей."""

import re
import unicodedata
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from typing import Self
from zoneinfo import ZoneInfo

from .config import ALL_INSTITUTES, Campus

KINDS = {"project": "Проекты", "squad": "Студотряды", "event": "Афиша"}
ICONS = {"project": "🎬", "squad": "⛺", "event": "📅"}
DIRECTIONS = (
    "Видеосъёмка",
    "Музыка",
    "ИЗО и дизайн",
    "Театр",
    "Медиа",
    "IT",
    "Наука",
    "Спорт",
    "Волонтёрство",
    "Педагогика",
    "Строительство",
    "Сервис",
    "Агрономия",
    "Экология",
    "Другое",
)
VIBES = ("Спокойно", "Драйв", "С нуля", "Эксперименты", "По плану", "На результат")
FORMATS = ("Очно", "Онлайн", "Гибрид")
AUDIENCES = ("Все курсы", "1 курс", "2 курс", "3 курс", "4 курс", "5–6 курс", "Магистратура")
CHOICES = {
    "direction": DIRECTIONS,
    "vibe": VIBES,
    "mode": FORMATS,
    "audience": AUDIENCES,
}
FIELDS = {
    "title": "Название",
    "direction": "Направление",
    "vibe": "Вайб",
    "mode": "Формат",
    "venue": "Площадка",
    "institute": "Институт",
    "audience": "Курс",
    "when": "Дата и время",
    "team": "Студотряд",
    "body": "Описание",
    "track": "Музыка",
}
LIMITS = {"title": (3, 60), "body": (20, 500), "venue": (2, 72), "track": (3, 90)}
REASONS = ("Личные данные", "Спам", "Опасный контент", "Неточность", "Не по теме")
MONTHS = (
    "январь",
    "февраль",
    "март",
    "апрель",
    "май",
    "июнь",
    "июль",
    "август",
    "сентябрь",
    "октябрь",
    "ноябрь",
    "декабрь",
)
DATETIME_FORMAT = "%d.%m.%Y %H:%M"
# This filter catches common contact details. All text still needs human review.
CONTACT = re.compile(
    r"[@＠]|(?:https?|tg|mailto|tel)\s*:|[\w-]+\.[a-zа-яё]{2,24}(?!\w)"
    r"|\b(?:t|vk|telegram)\s*\.\s*(?:me|ru|com)\b"
    r"|(?:\d[\s()+.,–—-]*){7,}|\b(?:тг|телеграм|telegram)\s*[:/]",
    re.I,
)


class Problem(ValueError):
    """Сообщение, которое можно безопасно показать пользователю."""


def normalize(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().replace("ё", "е").split())


def clean_field(name: str, value: str) -> str:
    if name in CHOICES:
        if value not in CHOICES[name]:
            raise Problem("Выбери вариант на клавиатуре.")
        return value
    low, high = LIMITS[name]
    clean = " ".join(unicodedata.normalize("NFKC", value).split())
    if not low <= len(clean) <= high or not any(c.isalpha() for c in clean):
        raise Problem(f"Введи текст от {low} до {high} знаков. Нужна хотя бы одна буква.")
    if any(unicodedata.category(c) in {"Cf", "Cc", "Cs"} for c in clean) or CONTACT.search(clean):
        raise Problem("Убери контакты, ссылки, длинные номера и скрытые символы.")
    return clean


def event_time(text: str, now: datetime) -> int:
    try:
        time = datetime.strptime(text.strip(), DATETIME_FORMAT).replace(tzinfo=now.tzinfo)
    except ValueError:
        raise Problem("Нужна дата с временем в формате ДД.ММ.ГГГГ ЧЧ:ММ.") from None
    if not now < time <= now + timedelta(days=366):
        raise Problem("Выбери будущее время в пределах года.")
    if datetime.fromtimestamp(time.timestamp(), now.tzinfo) != time:
        raise Problem("Укажи существующее местное время.")
    return int(time.timestamp())


@dataclass(frozen=True)
class Card:
    kind: str
    title: str
    direction: str
    vibe: str
    mode: str
    audience: str
    body: str
    venue: str = ""
    institute: str = ALL_INSTITUTES
    track: str = ""
    team: int | None = None
    starts: int | None = None

    @classmethod
    def validate(cls, raw: dict[str, str], now: datetime, campus: Campus) -> Self:
        kind = raw.get("kind", "")
        if kind not in KINDS:
            raise Problem("Неизвестный тип публикации.")
        mode = clean_field("mode", raw.get("mode", ""))
        institute = raw.get("institute", "")
        if institute not in (ALL_INSTITUTES, *campus.institutes):
            raise Problem("Выбери институт из списка.")
        team = raw.get("team") or ""
        if team and (kind == "squad" or not re.fullmatch(r"[1-9]\d{0,17}", team)):
            raise Problem("Проверь привязку к отряду.")
        return cls(
            kind=kind,
            title=clean_field("title", raw.get("title", "")),
            direction=clean_field("direction", raw.get("direction", "")),
            vibe=clean_field("vibe", raw.get("vibe", "")),
            mode=mode,
            audience=clean_field("audience", raw.get("audience", "")),
            body=clean_field("body", raw.get("body", "")),
            venue=clean_field("venue", raw.get("venue", "")) if mode != "Онлайн" else "",
            institute=institute,
            track=clean_field("track", raw["track"]) if raw.get("track") else "",
            starts=event_time(raw.get("when", ""), now) if kind == "event" else None,
            team=int(team) if team else None,
        )

    def draft(self, zone: ZoneInfo) -> dict[str, str]:
        result = {k: str(v or "") for k, v in asdict(self).items() if k != "starts"}
        if self.starts:
            result["when"] = datetime.fromtimestamp(self.starts, zone).strftime(DATETIME_FORMAT)
        return result

    def matches(self, filters: dict[str, str], now: datetime) -> bool:
        for key, value in filters.items():
            if not value:
                continue
            if key == "q":
                haystack = normalize(
                    " ".join(
                        (
                            self.title,
                            self.direction,
                            self.body,
                            self.track,
                            self.institute,
                            self.venue,
                        )
                    )
                )
                if not all(word in haystack for word in normalize(value).split()):
                    return False
            elif key == "days":
                if self.starts is None:
                    return False
                delta = datetime.fromtimestamp(self.starts, now.tzinfo).date() - now.date()
                if not 0 <= delta.days < int(value):
                    return False
            elif (
                key == "audience"
                and self.audience == AUDIENCES[0]
                or key == "institute"
                and self.institute == ALL_INSTITUTES
            ):
                continue
            elif key == "team":
                if str(self.team) != value:
                    return False
            elif normalize(getattr(self, key)) != normalize(value):
                return False
        return True


@dataclass(frozen=True)
class Period:
    label: str
    start: int
    end: int


def period(now: datetime, season: bool = False, previous: bool = False) -> Period:
    """Полуоткрытый интервал в часовой зоне бота. Сентябрь–февраль пересекает Новый год."""
    index = now.year * 12 + now.month - 1
    length = 6 if season else 1
    if season:
        index -= (now.month - 3) % 6
    if previous:
        index -= length

    def first(i: int) -> datetime:
        return datetime(i // 12, i % 12 + 1, 1, tzinfo=now.tzinfo)

    start, end = first(index), first(index + length)
    if season:
        label = (
            f"весна / лето {start.year}"
            if start.month == 3
            else f"осень / зима {start.year}–{end.year}"
        )
    else:
        label = f"{MONTHS[start.month - 1]} {start.year}"
    return Period(label, int(start.timestamp()), int(end.timestamp()))
