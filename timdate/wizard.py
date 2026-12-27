"""A publication form with a preview and individual field corrections."""

from dataclasses import dataclass, field
from datetime import datetime
from html import escape
from zoneinfo import ZoneInfo

from .db import Store
from .model import CHOICES, FIELDS, KINDS, LIMITS, Card, Problem, clean_field, event_time
from .ui import Button, Screen, choices, describe, grid, short

CANCEL = Button("Отменить", "cancel_form")
PREVIOUS = Button("‹ Назад", "w:back")
QUESTIONS = {
    "title": "Как называется инициатива? Напиши коротко, чтобы заголовок поместился в списке.",
    "direction": "Выбери одно основное направление.",
    "vibe": "Какой вайб у команды?",
    "mode": "В каком формате участвуют студенты?",
    "venue": "Где собирается группа? Укажи общедоступное место в вузе, например «Медиазал, корпус 2».",
    "institute": "Для какого института? Общевузовские инициативы видны при любом фильтре.",
    "audience": "Для какого курса?",
    "when": "Когда начало? Пришли дату и время по Москве в формате ДД.ММ.ГГГГ ЧЧ:ММ.",
    "team": "Если инициативу организует студотряд, выбери его из списка.",
    "body": "Что будете делать вместе? Укажи задачи, кому подойдёт и как присоединиться на открытой встрече. Без личных контактов и ссылок.",
    "track": "Хочешь добавить трек для настроения? Напиши исполнителя и название. Файл не нужен.",
}
TEXT_HINTS = {
    "title": "Название",
    "venue": "Площадка в вузе",
    "when": "ДД.ММ.ГГГГ ЧЧ:ММ",
    "body": "Описание и условия участия",
    "track": "Исполнитель — название",
}


def choose_kind() -> Screen:
    return Screen(
        "<b>Предложить публикацию</b>\n\nВыбери раздел. Перед публикацией текст проверит модератор.\n\n"
        "Пиши о команде, проекте или событии. Не присылай личные данные, документы, кружки и номера телефонов.",
        [
            [Button("🎬 Проект", "new:project"), Button("📅 Событие", "new:event")],
            [Button("⛺ Студотряд", "new:squad")],
            [CANCEL],
        ],
    )


@dataclass
class Form:
    raw: dict[str, str] = field(default_factory=dict)
    step: str = "title"
    editing: bool = False
    team_page: int = 0
    origin: int | None = None
    revision: int = 0

    def steps(self) -> list[str]:
        return [
            name
            for name in FIELDS
            if (name != "venue" or self.raw.get("mode") != "Онлайн")
            and (name != "when" or self.raw.get("kind") == "event")
            and (name != "team" or self.raw.get("kind") != "squad")
        ]

    def _set(self, value: str) -> None:
        self.raw[self.step] = value
        if self.step == "mode" and value == "Онлайн":
            self.raw.pop("venue", None)
        if self.editing:
            if self.step == "mode" and value != "Онлайн" and not self.raw.get("venue"):
                self.step = "venue"
                return
            self.step = "preview"
            self.editing = False
        else:
            steps = self.steps()
            self.step = (steps + ["preview"])[steps.index(self.step) + 1]

    def accept_text(self, text: str, now: datetime) -> None:
        if self.step == "when":
            event_time(text, now)
            self._set(text.strip())
        elif self.step in LIMITS:
            self._set(clean_field(self.step, text))
        else:
            raise Problem("Выбери действие кнопкой.")

    def click(self, action: str, store: Store, now: datetime) -> None:
        _, command, *args = action.split(":")
        if command == "back":
            if self.editing:
                self.step, self.editing = "edit", False
            elif self.step == "edit":
                self.step = "preview"
            elif self.step != "title":
                steps = self.steps()
                self.step = steps[steps.index(self.step) - 1]
        elif command == "pick":
            self._set(choices(self.step, store.campus)[int(args[0])])
        elif command == "team":
            store.verify_squad(int(args[0]), now)
            self._set(args[0])
        elif command == "teams":
            self.team_page = int(args[0])
        elif command == "skip" and self.step in ("team", "track"):
            self._set("")
        elif command == "edit":
            self.step = "edit"
        elif command == "change":
            self.editing = True
            self.step = args[0]
        else:
            raise Problem("Эта кнопка устарела.")

    def show(self, store: Store, actor: str, now: datetime, zone: ZoneInfo) -> Screen:
        if self.step == "edit":
            rows = grid([Button(FIELDS[key], f"w:change:{key}") for key in self.steps()])
            message = "<b>Что исправить?</b>"
            if self.origin:
                message += (
                    "\n\nПравки проверит модератор. До одобрения читатели видят прежнюю карточку."
                )
            return Screen(message, rows + [[Button("Предпросмотр", "w:back"), CANCEL]])
        if self.step == "preview":
            try:
                card = Card.validate(self.raw, now, store.campus)
                store.verify_squad(card.team, now)
                team = store.get(actor, card.team, now, public=True).card.title if card.team else ""
                body = describe(card, store.campus, zone, team)
                send = "Отправить правки на проверку" if self.origin else "Отправить на проверку"
                rows = [[Button(send, "submit", "success")]]
            except Problem as exc:
                body = escape(str(exc))
                rows = []
            return Screen(
                f"<b>Предпросмотр</b>\n\n{body}",
                rows + [[Button("Изменить", "w:edit"), CANCEL]],
            )

        steps = self.steps()
        key = self.step
        heading = f"<b>{KINDS[self.raw['kind']]} · {steps.index(key) + 1}/{len(steps)}</b>"
        message = f"{heading}\n\n{QUESTIONS[key]}"
        if key == "when" and zone.key != "Europe/Moscow":
            message = message.replace("по Москве", f"в зоне {escape(zone.key)}")
        rows = []
        if key in CHOICES or key == "institute":
            buttons = [
                Button(label, f"w:pick:{i}") for i, label in enumerate(choices(key, store.campus))
            ]
            rows = grid(buttons, 1 if key == "institute" else 2)
        elif key == "team":
            result = store.page(actor, "squad", now, index=self.team_page)
            self.team_page = result.index
            rows = [[Button(short(team.card.title), f"w:team:{team.id}")] for team in result.items]
            nav = []
            if self.team_page:
                nav.append(Button("←", f"w:teams:{self.team_page - 1}"))
            if self.team_page + 1 < result.pages:
                nav.append(Button("→", f"w:teams:{self.team_page + 1}"))
            if nav:
                rows.append(nav)
            if not result.total:
                message += "\n\nПока нет опубликованных отрядов."
            rows.append([Button("Без привязки", "w:skip")])
        elif key in LIMITS:
            low, high = LIMITS[key]
            message += f"\n\n<i>От {low} до {high} знаков.</i>"
            if key == "track":
                rows.append([Button("Без музыки", "w:skip")])
        if key != "team" and self.raw.get(key):
            message += "\n\nСейчас — " + escape(self.raw[key])
        rows.append([PREVIOUS, CANCEL] if key != "title" or self.editing else [CANCEL])
        return Screen(message, rows, TEXT_HINTS.get(key, ""))
