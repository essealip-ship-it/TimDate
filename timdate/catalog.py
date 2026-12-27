"""Каталог, комбинируемые фильтры, карточки и таблица лидеров."""

from dataclasses import dataclass, field
from datetime import datetime
from html import escape
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from .db import Entry, Store
from .model import FIELDS, ICONS, KINDS, REASONS, Problem, period
from .ui import BACK, DAYS, HOME, SQUADS_URL, STATUS, Button, Screen, choices, describe, grid, short

NAMES = {
    **KINDS,
    "mine": "Мои публикации",
    "updates": "Обновления",
    "saved": "Избранное",
    "joined": "Участвую",
    "pending": "На проверке",
    "reports": "Жалобы",
    "team": "Отряд · проекты и афиша",
}
FILTERS = {
    "direction": FIELDS["direction"],
    "vibe": FIELDS["vibe"],
    "institute": FIELDS["institute"],
    "audience": FIELDS["audience"],
    "mode": FIELDS["mode"],
    "days": "Когда",
    "q": "Поиск по тексту",
}
EMPTY = {
    "project": "Здесь появятся проекты после проверки. Предложи свой первым.",
    "event": "Ближайших событий пока нет. Можно предложить встречу или мастер-класс.",
    "squad": "Проверенных карточек пока нет. О студотрядах можно почитать на сайте вуза.",
    "saved": "На карточке нажми «Сохранить», чтобы вернуться к ней позже.",
    "joined": "Здесь появятся будущие события и команды, где ты отметил участие.",
    "mine": "Ты пока ничего не предлагал. Начни с проекта, события или отряда.",
    "updates": "Ты всё прочитал. Здесь появятся решения по заявкам и правки в избранном и «Участвую».",
    "pending": "Новых заявок пока нет.",
    "reports": "Открытых жалоб нет.",
    "team": "Пока нет связанных проектов и событий.",
}


@dataclass
class Browser:
    source: str = ""
    page: int = 0
    filters: dict[str, str] = field(default_factory=dict)
    selected: int = 0
    revision: int = 0
    referral: str = ""
    ranking_key: str = "month"

    def summary(self) -> str:
        labels = []
        for key, value in self.filters.items():
            if key == "team":
                continue
            label = DAYS[value] if key == "days" else value
            labels.append(f"{FILTERS[key]} · {escape(label)}")
        return "\n".join(labels)

    def filter_menu(self) -> Screen:
        rows = grid(
            [
                Button(("✓ " if key in self.filters else "") + label, f"filter:{key}")
                for key, label in FILTERS.items()
                if key != "days" or self.source == "event"
            ]
        )
        if self.filters:
            rows.append([Button("Сбросить всё", "reset")])
        rows += [[Button("Показать результаты", "back", "success")], [HOME]]
        return Screen(
            "<b>Фильтры</b>\n\n" + (self.summary() or "Можно выбрать несколько условий."), rows
        )

    def choose_filter(self, key: str, store: Store) -> Screen:
        rows: list[list[Button]] = []
        prompt = ""
        text = f"<b>{FILTERS[key]}</b>"
        if key == "q":
            text += "\n\nВведи слова из названия или описания, например «кино» или «сад»."
            prompt = "Что ищем?"
        else:
            options = choices(key, store.campus)
            rows = grid(
                [
                    Button(DAYS.get(label, label) if key == "days" else label, f"set:{key}:{i}")
                    for i, label in enumerate(options)
                ],
                1 if key in ("institute", "days") else 2,
            )
            if key in ("institute", "audience"):
                text += "\n\nВ выдачу попадут и общие инициативы. Чтобы увидеть все варианты, сними этот фильтр."
        if key in self.filters:
            rows.append([Button("Убрать условие", f"clear:{key}")])
        rows.append([Button("‹ К фильтрам", "filters")])
        return Screen(text, rows, prompt)

    def list_view(self, store: Store, actor: str, now: datetime) -> Screen:
        if self.source == "top":
            return self.top(store, actor, now)
        result = store.page(actor, self.source, now, self.filters, self.page)
        total, pages, self.page = result.total, result.pages, result.index
        title = NAMES[self.source]
        text = f"<b>{title}</b> · {total}"
        rows: list[list[Button]] = []
        if self.summary():
            text += "\n\n" + self.summary()
        if total == 0:
            text += "\n\n" + (
                "Совпадений нет. Попробуй убрать одно из условий."
                if self.summary()
                else EMPTY[self.source]
            )
        for item in result.items:
            card = item.card
            prefix = "⚡" if item.boost_until > now.timestamp() else ICONS[card.kind]
            if self.source in ("mine", "updates"):
                prefix = (
                    "Прошло"
                    if item.status == "active" and not item.public(now)
                    else STATUS[item.status]
                )
                if self.source == "updates" and item.status == "active" and item.revision:
                    prefix = "Обновлено"
            elif card.starts:
                prefix = datetime.fromtimestamp(card.starts, now.tzinfo).strftime("%d.%m %H:%M")
            if item.origin and item.status == "pending":
                prefix = "Правки"
            rows.append([Button(f"{prefix}  {short(card.title, 32)}", f"open:{item.id}")])
        if pages > 1:
            text += f"\n\nСтраница {self.page + 1} из {pages}"
            nav = []
            if self.page:
                nav.append(Button("← Предыдущие", "prev"))
            if self.page + 1 < pages:
                nav.append(Button("Следующие →", "next"))
            rows.append(nav)
        if self.source in KINDS:
            rows.append([Button("Фильтры", "filters"), Button("🔎 Поиск", "filter:q")])
            if self.filters:
                rows.append([Button("Сбросить фильтры", "reset")])
            if self.source == "squad":
                rows.append([Button("Студотряды на сайте вуза ↗", url=SQUADS_URL)])
        if self.source in (*KINDS, "mine"):
            rows.append([Button("＋ Предложить", "new", "success")])
        if self.source in ("pending", "reports"):
            rows.append([Button("‹ Модерация", "admin"), HOME])
        elif self.source == "team":
            rows.append([Button("‹ К отряду", f"open:{self.filters['team']}"), HOME])
        elif self.source in ("mine", "joined", "saved", "updates"):
            rows.append([Button("‹ Мой раздел", "personal"), HOME])
        else:
            rows.append([HOME])
        return Screen(text, rows)

    def detail(self, store: Store, actor: str, now: datetime, zone: ZoneInfo) -> Screen:
        item = store.get(actor, self.selected, now)
        self.revision = item.revision
        card = item.card
        stats = store.stats(actor, item.id, now)
        mine = item.owner == actor
        moderator = actor in store.mods
        team = ""
        if card.team:
            team = store.get(actor, card.team, now, public=True).card.title
        text = describe(card, store.campus, zone, team)
        rows: list[list[Button]] = []
        if item.public(now):
            if item.revision:
                text += "\n<i>Обновлено после проверки.</i>"
            event = card.kind == "event"
            if item.boost_until > now.timestamp():
                until = datetime.fromtimestamp(item.boost_until, zone)
                text += f"\n⚡ В начале списка до {until:%d.%m %H:%M}"
            text += f"\n\nОтметили участие · {stats.people}"
            if not event:
                text += f"\nПоддержали за месяц · {stats.votes}"
            if not mine:
                text += (
                    "\n<i>Отметка видна только в общем счётчике. Условия участия — в описании.</i>"
                )
                label = "Я иду" if event else "Хочу участвовать"
                rows.append(
                    [
                        Button(
                            "✓ Участвую · отменить" if stats.joined else label,
                            "leave" if stats.joined else "join",
                            None if stats.joined else "success",
                        )
                    ]
                )
                if not event:
                    rows.append(
                        [
                            Button(
                                "✓ Убрать голос" if stats.voted else "🌱 Поддержать",
                                "unvote" if stats.voted else "vote",
                            )
                        ]
                    )
            elif not event:
                text += f"\nПришли по приглашению · {stats.referrals}"
            rows.append(
                [
                    Button(
                        "★ Убрать" if stats.saved else "☆ Сохранить",
                        "unsave" if stats.saved else "save",
                    ),
                    Button("Поделиться", "share"),
                ]
            )
            if event:
                rows.append([Button("📅 Добавить в календарь", "calendar")])
            if card.kind == "squad":
                rows.append([Button("Проекты и афиша отряда", f"team:{item.id}")])
            if card.team:
                rows.append([Button("Открыть отряд", f"open:{card.team}")])
            if not mine and not moderator:
                rows.append([Button("Пожаловаться", "reasons:report")])
            if moderator:
                if stats.reports:
                    reasons = ", ".join(store.reasons(actor, item.id))
                    text += f"\n\n<b>Жалобы · {stats.reports}</b>\n{escape(reasons)}"
                    rows.append([Button("Закрыть жалобы", "dismiss")])
                rows.append([Button("Снять с публикации", "reasons:hide", "danger")])
        else:
            state = "Событие уже началось" if item.status == "active" else STATUS[item.status]
            text += f"\n\n<b>{state}</b>"
            if item.reason:
                text += f"\nПричина · {escape(item.reason)}"
            if item.origin:
                before = store.get(actor, item.origin, now).card.draft(zone)
                after = card.draft(zone)
                diff = [
                    f"{label} · {escape(short(before.get(key) or 'не указано', 120))}"
                    for key, label in FIELDS.items()
                    if before.get(key) != after.get(key)
                ]
                text += "\n\n<b>До правок</b>\n" + "\n".join(diff)
            if moderator and item.status == "pending":
                text += "\n\n<i>Проверь площадку, организатора, связь с отрядом, отсутствие личных данных и рекламы.</i>"
                rows.append(
                    [
                        Button(
                            "Принять правки" if item.origin else "Опубликовать",
                            "approve",
                            "success",
                        ),
                        Button("Вернуть", "reasons:decline", "danger"),
                    ]
                )
            if mine and item.status in ("declined", "hidden"):
                rows.append([Button("Исправить и подать заново", "retry")])
        if mine:
            if item.status == "active":
                edit = store.pending_edit(item.id)
                rows.append(
                    [
                        Button("Правки на проверке", f"open:{edit}")
                        if edit
                        else Button("Редактировать", "revise")
                    ]
                )
            rows.append(
                [
                    Button(
                        "Удалить правки" if item.origin else "Удалить публикацию",
                        "remove",
                        "danger",
                    )
                ]
            )
        rows.append([BACK, HOME] if self.source else [HOME])
        return Screen(text, rows)

    def share(self, item: Entry, username: str) -> Screen:
        link = f"https://t.me/{username}?start=p_{item.code}"
        url = "https://t.me/share/url?" + urlencode({"url": link, "text": item.card.title})
        text = f"<b>{escape(item.card.title)}</b>\n\n<code>{link}</code>"
        if item.card.kind != "event":
            text += (
                "\n\nКогда новый участник впервые отметится по этой ссылке, команда получит "
                "6 часов в начале списка. Максимум — 72 часа вперёд. На рейтинг это не влияет."
            )
        return Screen(
            text, [[Button("Поделиться в Telegram ↗", url=url)], [Button("‹ К карточке", "detail")]]
        )

    def reasons(self, action: str) -> Screen:
        title = "Что случилось?" if action == "report" else "Укажи причину решения"
        return Screen(
            f"<b>{title}</b>",
            [[Button(label, f"reason:{action}:{i}")] for i, label in enumerate(REASONS)]
            + [[Button("‹ К карточке", "detail")]],
        )

    def top(self, store: Store, actor: str, now: datetime) -> Screen:
        previous = self.ranking_key.startswith("prev")
        interval = period(now, "season" in self.ranking_key, previous)
        ranked = store.ranking(interval)
        text = (
            f"🏆 <b>Топ · {interval.label}</b>\n\n"
            "Один голос за каждую команду в месяц. Сезон складывается из шести месяцев. "
            "При равенстве выше тот, кто получил первый голос раньше."
        )
        if not ranked:
            text += "\n\nПока нет голосов за этот период."
        rows = [
            [Button(f"{i}. {short(item.card.title, 26)}  ·  {n}", f"open:{item.id}")]
            for i, (item, n) in enumerate(ranked, 1)
        ]
        if previous:
            winner = store.award_title(interval)
            if winner:
                text += f"\n\n🎁 Telegram Premium вручён · {escape(winner)}"
            elif ranked and actor in store.mods:
                key = f"award:{interval.start}:{ranked[0][0].id}"
                rows.append([Button("Отметить вручение Premium", key)])
        rows += [
            [Button("Месяц", "top:month"), Button("Сезон", "top:season")],
            [Button("Прошлый месяц", "top:prev_month"), Button("Прошлый сезон", "top:prev_season")],
            [HOME],
        ]
        return Screen(text, rows)

    def award(self, store: Store, actor: str, now: datetime, action: str) -> Screen:
        cmd, start, winner = action.split(":")
        interval = period(now, "season" in self.ranking_key, previous=True)
        if actor not in store.mods or int(start) != interval.start:
            raise Problem("Открой итоги заново.")
        if cmd == "record":
            store.record_award(actor, now, interval, int(winner))
            return self.top(store, actor, now)
        item = store.get(actor, int(winner), now, public=True)
        return Screen(
            f"<b>{escape(item.card.title)} · {interval.label}</b>\n\n"
            "Подтверди, только если представитель команды уже получил Telegram Premium. "
            "Бот сохранит отметку, покупка и отправка подарка не выполняются.",
            [
                [Button("Подтверждаю вручение", f"record:{start}:{winner}", "success")],
                [Button("Отмена", "back")],
            ],
        )
