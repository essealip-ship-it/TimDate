"""Private Telegram chats only. Transport never receives moderator privileges from callback data."""

import asyncio
import logging
from collections import OrderedDict, deque
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from time import monotonic
from typing import Any

from telegram import (
    Bot,
    BotCommand,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputFile,
    InputProfilePhotoStatic,
    LinkPreviewOptions,
    Update,
)
from telegram.constants import ChatType, ParseMode
from telegram.error import BadRequest, TelegramError
from telegram.ext import Application, CallbackQueryHandler, ContextTypes, MessageHandler, filters
from telegram.request import BaseRequest

from .config import ConfigError
from .engine import MAX_SESSIONS, Engine
from .ui import Screen

App = Application[Any, Any, Any, Any, Any, Any]
LOG = logging.getLogger("timdate")
COMMANDS = (
    ("start", "Главное меню"),
    ("projects", "Проекты и команды"),
    ("events", "Афиша Тимирязевки"),
    ("squads", "Студенческие отряды"),
    ("top", "Топ месяца и сезона"),
    ("new", "Предложить публикацию"),
    ("mine", "Избранное, участие и публикации"),
    ("updates", "Решения по заявкам и изменения"),
    ("help", "Как это работает"),
    ("privacy", "Данные и удаление"),
    ("id", "Мой Telegram ID"),
    ("cancel", "Выйти из формы"),
)


def keyboard(page: Screen) -> InlineKeyboardMarkup | None:
    if not page.rows:
        return None
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    b.text, callback_data=b.action or None, url=b.url or None, style=b.style
                )
                for b in row
            ]
            for row in page.rows
        ]
    )


def verify_identity(bot: Bot, expected: str) -> None:
    if bot.username.casefold() != expected.casefold():
        raise ConfigError("Токен принадлежит другому боту. Сверьте BOT_USERNAME и токен.")


async def inspect_bot(token: str, expected: str, brand: bool = False) -> None:
    async with Bot(token) as bot:
        verify_identity(bot, expected)
        if brand:
            avatar = Path(__file__).parent / "assets" / "avatar.jpg"
            upload = InputFile(
                await asyncio.to_thread(avatar.read_bytes), filename="avatar.jpg", attach=True
            )
            await bot.set_my_profile_photo(InputProfilePhotoStatic(upload))
            await bot.set_my_name("TimDate · Тимирязевка")
            await bot.set_my_short_description(
                "Проекты, студотряды и афиша Тимирязевки. Неофициальный студенческий бот."
            )
            await bot.set_my_description(
                "Найди занятие после пар, собери команду для проекта или предложи событие в РГАУ-МСХА имени К. А. Тимирязева. "
                "Люди ближе, чем кажется 🌱\n\nНеофициальная студенческая инициатива."
            )
            print("Обновлены аватар, имя и описания.")
        info = await bot.get_webhook_info()
        print(
            f"@{bot.username} · подключение установлено. Активный webhook — {'да' if info.url else 'нет'}."
        )


class Transport:
    def __init__(self, engine: Engine):
        self.engine = engine
        self.timer: asyncio.TimerHandle | None = None
        self.recent: OrderedDict[str, deque[float]] = OrderedDict()

    def _expire(self) -> None:
        self.engine.expire(datetime.now(self.engine.zone))
        while self.recent and next(iter(self.recent.values()))[-1] < monotonic() - 60:
            self.recent.popitem(last=False)
        self.timer = asyncio.get_running_loop().call_later(60, self._expire)

    def throttled(self, actor: str) -> bool:
        now = monotonic()
        times = self.recent.pop(actor, deque(maxlen=8))
        limited = len(times) == 8 and now - times[0] < 4
        times.append(now)
        self.recent[actor] = times
        if len(self.recent) > MAX_SESSIONS:
            self.recent.popitem(last=False)
        return limited

    async def start(self, app: App) -> None:
        verify_identity(app.bot, self.engine.username)
        if (await app.bot.get_webhook_info()).url:
            raise ConfigError(
                "У бота уже работает webhook. Оставил его без изменений, запуск polling отменён."
            )
        await app.bot.set_my_commands([BotCommand(*pair) for pair in COMMANDS])
        self._expire()
        print(f"@{app.bot.username} · TimDate запущен. Для остановки нажмите Ctrl+C.", flush=True)

    async def stop(self, app: App) -> None:
        if self.timer:
            self.timer.cancel()

    async def receive(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        chat, sender = update.effective_chat, update.effective_user
        query = update.callback_query
        if (
            not chat
            or not sender
            or sender.is_bot
            or chat.type != ChatType.PRIVATE
            or chat.id != sender.id
        ):
            if query:
                await query.answer()
            return
        if self.throttled(self.engine.store.actor(sender.id)):
            if query:
                await query.answer("Подожди несколько секунд.")
            return
        if query:
            data = query.data if isinstance(query.data, str) else ""
            page = self.engine.handle(sender.id, callback=data)
            # A late callback can still have a valid result to display.
            with suppress(BadRequest):
                await query.answer(text=page.notice or None)
        elif update.message:
            page = self.engine.handle(sender.id, text=update.message.text)
        else:
            return
        if not page.text:
            return
        if page.calendar:
            await context.bot.send_document(
                chat.id,
                InputFile(page.calendar.encode("utf-8"), filename="timdate.ics"),
                caption="Открой файл, чтобы добавить событие в календарь.",
            )
        markup = keyboard(page)
        preview = LinkPreviewOptions(is_disabled=True)
        if query and query.message:
            try:
                await query.edit_message_text(
                    page.text,
                    parse_mode=ParseMode.HTML,
                    reply_markup=markup,
                    link_preview_options=preview,
                )
                return
            except BadRequest as exc:
                if "message is not modified" in str(exc).casefold():
                    return
                # A deleted or uneditable message can be replaced in the same private chat.
        await context.bot.send_message(
            chat.id,
            page.text,
            parse_mode=ParseMode.HTML,
            reply_markup=markup,
            link_preview_options=preview,
        )


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    LOG.error("Ошибка обработки Telegram (%s)", type(context.error).__name__)
    if (
        isinstance(update, Update)
        and update.effective_chat
        and update.effective_chat.type == ChatType.PRIVATE
    ):
        with suppress(TelegramError):
            await context.bot.send_message(
                update.effective_chat.id,
                "Не удалось показать результат. Проверь «Мой раздел» через /start.",
            )


def build(token: str, engine: Engine, *, request: BaseRequest | None = None) -> App:
    transport = Transport(engine)
    builder = (
        Application.builder()
        .token(token)
        .concurrent_updates(False)
        .post_init(transport.start)
        .post_shutdown(transport.stop)
    )
    if request is not None:
        builder = builder.request(request).get_updates_request(request)
    app = builder.build()
    app.add_handler(
        MessageHandler(filters.ChatType.PRIVATE & filters.UpdateType.MESSAGE, transport.receive)
    )
    app.add_handler(CallbackQueryHandler(transport.receive))
    app.add_error_handler(on_error)
    return app
