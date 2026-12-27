"""Transport-independent, single-worker dialogue controller."""

import re
import secrets
from collections import OrderedDict
from dataclasses import dataclass, field, replace
from datetime import datetime
from html import escape
from zoneinfo import ZoneInfo

from .calendar_export import event_file
from .catalog import Browser
from .db import Store
from .model import REASONS, Problem
from .ui import HOME, Button, Screen, choices
from .wizard import Form, choose_kind

SESSION_SECONDS = 1800
MAX_SESSIONS = 4096
RECHECK = {"join", "save", "vote", "calendar", "share", "reason", "dismiss", "confirm_remove"}
MENU = {
    "/start": "home",
    "/menu": "home",
    "/cancel": "home",
    "/help": "help",
    "/projects": "list:project",
    "/squads": "list:squad",
    "/events": "list:event",
    "/top": "top:month",
    "/new": "new",
    "/mine": "personal",
    "/updates": "list:updates",
    "/saved": "list:saved",
    "/moderation": "admin",
    "/admin": "admin",
    "/privacy": "privacy",
    "/delete": "erase",
}
HELP = (
    "<b>Как устроен TimDate</b>\n\n"
    "Выбирай проекты и события Тимирязевки. В фильтрах можно совместить направление, институт, курс и вайб. "
    "«Участвую» добавит карточку в твой список и увеличит общий счётчик. Для записи следуй описанию организатора.\n\n"
    "«Предложить» отправит публикацию на ручную проверку. Решение появится в разделе «Обновления» (/updates). "
    "Если видишь нарушение, открой карточку и нажми «Пожаловаться».\n\n"
    "Бот студенческий, неофициальный. Не публикуй персональные данные и личные контакты."
)
PRIVACY = (
    "<b>Данные и приватность</b>\n\n"
    "Одобренные тексты видны всем пользователям бота. Черновики и фильтры живут в памяти до 30 минут бездействия. "
    "Не присылай документы, видео, телефоны и личные адреса.\n\n"
    "База хранит зашифрованные тексты, технические сведения о публикациях и псевдонимный код вместо твоего Telegram ID. "
    "По коду бот находит твои публикации, отметки участия, приглашения, голоса, сохранения и жалобы. "
    "Модераторы проверяют тексты и причины жалоб. Другим участникам доступны только общие счётчики.\n\n"
    "Удаление данных в боте не очищает историю чата в Telegram."
)


@dataclass
class Session:
    seen: float
    browser: Browser = field(default_factory=Browser)
    form: Form | None = None
    searching: bool = False
    actions: dict[str, str] = field(default_factory=dict)
    last: Screen | None = None

    def render(self, page: Screen) -> Screen:
        # Only accept a key from the most recent screen issued to this sender.
        self.actions.clear()
        buttons: list[list[Button]] = []
        prefix = secrets.token_urlsafe(8)
        for row in page.rows:
            packed: list[Button] = []
            for btn in row:
                if btn.url:
                    packed.append(btn)
                else:
                    key = f"{prefix}.{len(self.actions)}"
                    self.actions[key] = btn.action
                    packed.append(replace(btn, action=key))
            buttons.append(packed)
        self.last = replace(page, rows=buttons, calendar="")
        return replace(self.last, calendar=page.calendar) if page.calendar else self.last


class Engine:
    def __init__(self, store: Store, username: str, zone: ZoneInfo) -> None:
        self.store = store
        self.username = username
        self.zone = zone
        self.sessions: OrderedDict[str, Session] = OrderedDict()

    def expire(self, now: datetime) -> None:
        cutoff = now.timestamp() - SESSION_SECONDS
        while self.sessions and next(iter(self.sessions.values())).seen <= cutoff:
            self.sessions.popitem(last=False)

    def handle(
        self,
        user_id: int,
        *,
        text: str | None = None,
        callback: str | None = None,
        now: datetime | None = None,
    ) -> Screen:
        now = now.astimezone(self.zone) if now else datetime.now(self.zone)
        actor = self.store.actor(user_id)
        self.expire(now)
        s = self.sessions.pop(actor, None) or Session(now.timestamp())
        s.seen = now.timestamp()
        self.sessions[actor] = s
        if len(self.sessions) > MAX_SESSIONS:
            self.sessions.popitem(last=False)
        try:
            if callback is not None:
                if callback not in s.actions:
                    return Screen(
                        "", notice="Кнопка устарела. Используй последнее сообщение или /start."
                    )
                action = s.actions[callback]
                if action.partition(":")[0] in RECHECK:
                    browser = s.browser
                    current = self.store.get(actor, browser.selected, now)
                    if current.revision != browser.revision:
                        page = browser.detail(self.store, actor, now, self.zone)
                        page.text = (
                            "Карточка изменилась. Проверь новые условия и нажми ещё раз.\n\n"
                            + page.text
                        )
                        self.store.read(actor, browser.selected)
                        return s.render(page)
            elif text and text.strip().startswith("/"):
                command, _, params = text.strip().partition(" ")
                command = command.lower().partition("@")[0]
                if command == "/id":
                    return s.render(Screen(f"Твой Telegram ID — <code>{user_id}</code>", [[HOME]]))
                s.form, s.searching = None, False
                if command == "/start" and re.fullmatch(r"p_[A-Za-z0-9_-]{16}", params):
                    item = self.store.shared(params[2:], now)
                    s.browser = Browser(selected=item.id, referral=item.code)
                    action = "detail"
                else:
                    action = MENU.get(command, "help")
            else:
                return self._input(s, actor, text, now)
            if action != "filter:q":
                s.searching = False
            page = self._action(s, actor, action, now)
            return s.render(page)
        except Problem as exc:
            if s.form:
                warning = s.form.show(self.store, actor, now, self.zone)
                warning.text = f"⚠️ {escape(str(exc))}\n\n" + warning.text
                return s.render(warning)
            return s.render(Screen(escape(str(exc)), [[HOME]]))

    def _input(self, s: Session, actor: str, text: str | None, now: datetime) -> Screen:
        if not text:
            return self._hint(s, "Принимаю только текст и нажатия кнопок. Файл в базе не сохранён.")
        if s.form:
            s.form.accept_text(text, now)
            return s.render(s.form.show(self.store, actor, now, self.zone))
        if s.searching:
            query = " ".join(text.split())
            if not 2 <= len(query) <= 64:
                return self._hint(s, "Для поиска нужно от 2 до 64 знаков.")
            s.browser.filters["q"] = query
            s.browser.page = 0
            s.searching = False
            return s.render(s.browser.list_view(self.store, actor, now))
        return self._hint(s, "Открой /start или выбери действие кнопкой.")

    @staticmethod
    def _hint(s: Session, hint: str) -> Screen:
        # Never resend an old publication after it has been removed or hidden.
        if not s.last or not (s.form or s.searching):
            return s.render(Screen(hint, [[HOME]]))
        return replace(s.last, text=f"{hint}\n\n{s.last.text}")

    def _home(self, actor: str, now: datetime) -> Screen:
        campus = self.store.campus
        unread = self.store.unread(actor, now)
        personal = f"Мой раздел · {unread}" if unread else "Мой раздел"
        rows = [
            [
                Button("🌱 Проекты", "list:project", "success"),
                Button("📅 Афиша", "list:event", "success"),
            ],
            [Button("⛺ Студотряды", "list:squad"), Button("🏆 Топ", "top:month")],
            [Button("＋ Предложить", "new"), Button(personal, "personal")],
            [Button("Как это работает", "help")],
        ]
        if actor in self.store.mods:
            waiting = sum(
                self.store.page(actor, q, now, size=1).total for q in ("pending", "reports")
            )
            rows.append([Button(f"Модерация · {waiting}" if waiting else "Модерация", "admin")])
        return Screen(
            f"<b>TimDate · Тимирязевка</b>\n{escape(campus.name)}\n\n"
            "Сними короткометражку, собери группу или найди занятие после пар. "
            "Здесь собраны проекты, события и студотряды вуза.\n\n"
            "<i>Люди ближе, чем кажется.</i>",
            rows,
        )

    def _admin(self, actor: str, now: datetime) -> Screen:
        pending = self.store.page(actor, "pending", now, size=1).total
        reports = self.store.page(actor, "reports", now, size=1).total
        return Screen(
            "<b>Модерация</b>\n\nПроверяй организатора и площадку. Студотряды и связанные публикации сверяй с представителем отряда. "
            "Не запрашивай документы через бота.\n\n"
            "Победители доступны в итогах прошлых периодов. Выдача Telegram Premium вручную вне бота, без автоматических списаний.",
            [
                [
                    Button(f"Заявки · {pending}", "list:pending", "success"),
                    Button(f"Жалобы · {reports}", "list:reports"),
                ],
                [
                    Button("Итоги месяца", "top:prev_month"),
                    Button("Итоги сезона", "top:prev_season"),
                ],
                [HOME],
            ],
        )

    def _action(self, s: Session, actor: str, action: str, now: datetime) -> Screen:
        cmd, *args = action.split(":")
        if cmd in ("home", "cancel_form"):
            s.form = None
            s.browser = Browser()
            return self._home(actor, now)
        if cmd == "help":
            return Screen(HELP, [[Button("Мои данные", "privacy"), HOME]])
        if cmd == "privacy":
            return Screen(PRIVACY, [[Button("Удалить мои данные", "erase", "danger")], [HOME]])
        if cmd == "erase":
            return Screen(
                "<b>Удалить все данные?</b>\n\nИсчезнут твои публикации, голоса, жалобы, избранное и отметки участия. Восстановить их будет нельзя.",
                [
                    [Button("Да, удалить всё", "confirm_erase", "danger")],
                    [Button("Отмена", "home")],
                ],
            )
        if cmd == "confirm_erase":
            self.store.erase(actor)
            self.sessions.pop(actor, None)
            return Screen("Данные удалены. Для нового старта нажми /start.")
        if cmd == "personal":
            unread = self.store.unread(actor, now)
            return Screen(
                "<b>Мой раздел</b>",
                [
                    [
                        Button(
                            f"Обновления · {unread}", "list:updates", "success" if unread else None
                        )
                    ],
                    [Button("☆ Избранное", "list:saved"), Button("Участвую", "list:joined")],
                    [Button("Мои публикации", "list:mine")],
                    [Button("Мои данные", "privacy"), HOME],
                ],
            )
        if cmd == "admin":
            return self._admin(actor, now)
        if cmd == "review_next":
            queue = args[0]
            remaining = self.store.page(actor, queue, now, size=1).items
            if not remaining:
                return self._admin(actor, now)
            s.browser = Browser(source=queue, selected=remaining[0].id)
            return s.browser.detail(self.store, actor, now, self.zone)
        if cmd in ("new", "retry", "revise", "w", "submit"):
            return self._form(s, actor, action, now)
        if cmd in ("list", "top", "team"):
            if cmd == "team":
                self.store.verify_squad(int(args[0]), now)
                s.browser = Browser(source="team", filters={"team": args[0]})
            elif cmd == "top":
                s.browser = Browser(source="top", ranking_key=args[0])
            else:
                s.browser = Browser(source=args[0])
            return s.browser.list_view(self.store, actor, now)
        b = s.browser
        if cmd in ("award", "record"):
            return b.award(self.store, actor, now, action)
        if cmd == "filter":
            s.searching = args[0] == "q"
            return b.choose_filter(args[0], self.store)
        if cmd in ("clear", "set", "filters"):
            if cmd == "clear":
                b.filters.pop(args[0], None)
            elif cmd == "set":
                b.filters[args[0]] = choices(args[0], self.store.campus)[int(args[1])]
            b.page = 0
            return b.filter_menu()
        if cmd in ("prev", "next", "reset", "back"):
            if cmd == "reset":
                b.filters.clear()
                b.page = 0
            elif cmd != "back":
                b.page += 1 if cmd == "next" else -1
            return b.list_view(self.store, actor, now)
        if cmd == "open":
            b.selected = int(args[0])
        elif cmd == "share":
            return b.share(self.store.get(actor, b.selected, now, public=True), self.username)
        elif cmd == "calendar":
            item = self.store.get(actor, b.selected, now, public=True)
            return replace(
                b.detail(self.store, actor, now, self.zone), calendar=event_file(item, now)
            )
        elif cmd in ("save", "unsave"):
            self.store.bookmark(actor, b.selected, now, cmd == "save")
        elif cmd in ("vote", "unvote"):
            self.store.vote(actor, b.selected, now, cmd == "vote")
        elif cmd in ("join", "leave"):
            self.store.participate(actor, b.selected, now, cmd == "join", b.referral)
        elif cmd == "remove":
            item = self.store.get(actor, b.selected, now)
            question = (
                "Удалить эти правки? Публичная карточка сохранится."
                if item.origin
                else "Удалить эту публикацию вместе с голосами и отметками?"
            )
            return Screen(
                question,
                [[Button("Да, удалить", "confirm_remove", "danger"), Button("Отмена", "detail")]],
            )
        elif cmd == "confirm_remove":
            self.store.remove(actor, b.selected)
            return Screen("Публикация удалена.", [[Button("Мои публикации", "list:mine"), HOME]])
        elif cmd == "reasons":
            return b.reasons(args[0])
        elif cmd in ("reason", "approve", "dismiss"):
            decision = args[0] if cmd == "reason" else cmd
            reason = REASONS[int(args[1])] if cmd == "reason" else ""
            if decision == "report":
                self.store.report(actor, b.selected, now, reason)
                return Screen("Спасибо. Модератор проверит публикацию.", [[HOME]])
            self.store.moderate(actor, b.selected, now, decision, reason)
            confirm = {
                "approve": "Опубликовано.",
                "decline": "Заявка возвращена.",
                "hide": "Снято с публикации.",
                "dismiss": "Жалобы закрыты.",
            }
            admin = self._admin(actor, now)
            admin.text = confirm[decision] + "\n\n" + admin.text
            if (
                b.source in ("pending", "reports")
                and self.store.page(actor, b.source, now, size=1).total
            ):
                label = "Следующая заявка" if b.source == "pending" else "Следующая жалоба"
                admin.rows.insert(0, [Button(label, "review_next:" + b.source, "success")])
            return admin
        elif cmd != "detail":
            raise Problem("Действие устарело.")
        result = b.detail(self.store, actor, now, self.zone)
        if cmd == "open":
            self.store.read(actor, b.selected)
        return result

    def _form(self, s: Session, actor: str, action: str, now: datetime) -> Screen:
        cmd, *args = action.split(":")
        if cmd == "new":
            if not args:
                return choose_kind()
            s.form = Form({"kind": args[0]})
        elif cmd in ("retry", "revise"):
            item = self.store.get(actor, s.browser.selected, now)
            allowed = ("active",) if cmd == "revise" else ("declined", "hidden")
            if item.owner != actor or item.status not in allowed:
                raise Problem("Эту заявку нельзя изменить.")
            origin = item.id if cmd == "revise" else item.origin
            s.form = Form(
                item.card.draft(self.zone),
                "edit",
                origin=origin,
                revision=item.revision if origin else 0,
            )
        elif not s.form:
            raise Problem("Открой новую форму.")
        elif cmd == "submit":
            self.store.submit(
                actor, s.form.raw, now, origin=s.form.origin, revision=s.form.revision
            )
            title = "Правки на проверке" if s.form.origin else "Заявка на проверке"
            s.form = None
            return Screen(
                f"✅ <b>{title}</b>\n\nРешение появится в разделе «Обновления» (/updates).",
                [[Button("Мои публикации", "list:mine"), HOME]],
            )
        else:
            s.form.click(action, self.store, now)
        return s.form.show(self.store, actor, now, self.zone)
