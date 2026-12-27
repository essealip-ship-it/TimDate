import asyncio
import json
from datetime import datetime, timedelta
from unittest.mock import patch

import pytest
from telegram import Bot, Update
from telegram.request import BaseRequest

from timdate.config import DEFAULT_BOT, ConfigError, Settings, initialize, parse_moderators
from timdate.telegram_app import COMMANDS, Transport, build, inspect_bot

TOKEN = "12345:" + "x" * 35
ME = {"id": 12345, "is_bot": True, "first_name": "Demo", "username": DEFAULT_BOT}
USER = {"id": 32, "first_name": "Reader", "is_bot": False}


class FakeRequest(BaseRequest):
    read_timeout = 5

    def __init__(self):
        self.calls = []
        self.webhook = ""
        self.fail_edit = False
        self.fail_answer = False

    async def initialize(self):
        pass

    async def shutdown(self):
        pass

    async def do_request(self, url, method, request_data=None, **kwargs):
        name = url.split("/")[-1]
        params = request_data.parameters if request_data else {}
        self.calls.append((name, params))
        if name == "getMe":
            result = ME
        elif name == "getWebhookInfo":
            result = {
                "url": self.webhook,
                "has_custom_certificate": False,
                "pending_update_count": 0,
            }
        elif name == "deleteWebhook":
            result = True
        elif name == "getUpdates":
            await asyncio.sleep(0.01)
            result = (
                [] if params.get("offset") else [{"update_id": 42, "message": message("/start")}]
            )
        elif name in (
            "setMyCommands",
            "setMyProfilePhoto",
            "setMyDescription",
            "setMyName",
            "setMyShortDescription",
            "answerCallbackQuery",
        ):
            if name == "answerCallbackQuery" and self.fail_answer:
                return 400, b'{"ok":false,"error_code":400,"description":"query is too old"}'
            if name == "setMyProfilePhoto":
                assert request_data.multipart_data
            result = True
        elif name == "sendDocument":
            files = request_data.multipart_data
            assert files["document"][0] == "timdate.ics"
            assert files["document"][1].startswith(b"BEGIN:VCALENDAR")
            result = message("file", sender=ME)
        elif name in ("sendMessage", "editMessageText"):
            if name == "editMessageText" and self.fail_edit:
                return (
                    400,
                    b'{"ok":false,"error_code":400,"description":"message to edit not found"}',
                )
            result = message(params["text"], sender=ME)
        else:
            raise AssertionError(name)
        return 200, json.dumps({"ok": True, "result": result}).encode()


def message(text, sender=USER, group=False):
    return {
        "message_id": 77,
        "date": 1770000000,
        "chat": {"id": -111 if group else USER["id"], "type": "group" if group else "private"},
        "from": sender,
        "text": text,
    }


def click(data):
    return {
        "id": "query1",
        "from": USER,
        "chat_instance": "test",
        "message": message("menu", ME),
        "data": data,
    }


async def test_real_dispatcher_fake_network(engine):
    fake = FakeRequest()
    app = build(TOKEN, engine, request=fake)
    async with app:
        await app.post_init(app)
        try:
            assert [name for name, _ in fake.calls] == ["getMe", "getWebhookInfo", "setMyCommands"]
            assert len(fake.calls[-1][1]["commands"]) == len(COMMANDS)
            await app.process_update(
                Update.de_json({"update_id": 1, "message": message("/start", group=True)}, app.bot)
            )
            assert len(fake.calls) == 3
            await app.process_update(
                Update.de_json({"update_id": 2, "message": message("/start")}, app.bot)
            )
            name, params = fake.calls[-1]
            assert name == "sendMessage" and "Тимирязевка" in params["text"]
            assert params["parse_mode"] == "HTML"
            first = params["reply_markup"]["inline_keyboard"][0][0]
            assert first["style"] == "success"
            callback = click(first["callback_data"])
            await app.process_update(
                Update.de_json({"update_id": 3, "callback_query": callback}, app.bot)
            )
            assert fake.calls[-2][0] == "answerCallbackQuery"
            assert fake.calls[-1][0] == "editMessageText" and "Проекты" in fake.calls[-1][1]["text"]
            next_key = fake.calls[-1][1]["reply_markup"]["inline_keyboard"][-1][0]["callback_data"]
            await app.process_update(
                Update.de_json({"update_id": 4, "callback_query": callback}, app.bot)
            )
            assert (
                fake.calls[-1][0] == "answerCallbackQuery"
                and "устарела" in fake.calls[-1][1]["text"]
            )
            fake.fail_edit = True
            fake.fail_answer = True
            await app.process_update(
                Update.de_json({"update_id": 5, "callback_query": click(next_key)}, app.bot)
            )
            assert fake.calls[-1][0] == "sendMessage" and "Тимирязевка" in fake.calls[-1][1]["text"]
        finally:
            await app.post_shutdown(app)


async def test_calendar_file_upload(engine, db, raw):
    time = datetime.now(engine.zone)
    event = {**raw, "kind": "event", "when": (time + timedelta(days=1)).strftime("%d.%m.%Y %H:%M")}
    number = db.submit(db.actor(1), event, time)
    db.moderate(db.actor(9), number, time, "approve")
    fake = FakeRequest()
    app = build(TOKEN, engine, request=fake)
    async with app:
        await app.process_update(
            Update.de_json({"update_id": 1, "message": message("/events")}, app.bot)
        )
        for i, label in enumerate(["Сад в кадре", "Добавить в календарь"], 2):
            rows = fake.calls[-1][1]["reply_markup"]["inline_keyboard"]
            token = next(b["callback_data"] for row in rows for b in row if label in b["text"])
            await app.process_update(
                Update.de_json({"update_id": i, "callback_query": click(token)}, app.bot)
            )
        assert [c[0] for c in fake.calls[-3:]] == [
            "answerCallbackQuery",
            "sendDocument",
            "editMessageText",
        ]


@pytest.mark.parametrize("wrong_bot", [False, True])
async def test_prevent_webhook_loss_or_wrong_bot(engine, wrong_bot):
    fake = FakeRequest()
    if wrong_bot:
        engine.username = "wrong_bot"
    else:
        fake.webhook = "https://example.org/hook"
    app = build(TOKEN, engine, request=fake)
    async with app:
        with pytest.raises(ConfigError):
            await app.post_init(app)
    assert all(name in ("getMe", "getWebhookInfo") for name, _ in fake.calls)


async def test_brand_upload():
    fake = FakeRequest()
    bot = Bot(TOKEN, request=fake, get_updates_request=fake)
    with patch("timdate.telegram_app.Bot", return_value=bot):
        await inspect_bot(TOKEN, DEFAULT_BOT, True)
    assert [name for name, _ in fake.calls] == [
        "getMe",
        "setMyProfilePhoto",
        "setMyName",
        "setMyShortDescription",
        "setMyDescription",
        "getWebhookInfo",
    ]


def test_rate_limit_per_actor(engine):
    transport = Transport(engine)
    for _ in range(8):
        assert not transport.throttled("one")
    assert transport.throttled("one") and not transport.throttled("two")


def test_full_polling_loop_without_telegram(engine):
    fake = FakeRequest()
    app = build(TOKEN, engine, request=fake)
    with asyncio.Runner() as runner:
        loop = runner.get_loop()

        def finish_if_sent():
            if any(name == "sendMessage" for name, _ in fake.calls):
                app.stop_running()
            else:
                loop.call_later(0.01, finish_if_sent)

        loop.call_later(0.02, finish_if_sent)
        loop.call_later(4, loop.stop)
        app.run_polling(close_loop=False, stop_signals=None, drop_pending_updates=False)
    methods = [name for name, _ in fake.calls]
    assert "getUpdates" in methods and methods.count("sendMessage") == 1
    assert not app.running and not app.updater.running


def test_env(tmp_path, monkeypatch):
    for k in ("TELEGRAM_BOT_TOKEN", "MODERATOR_IDS", "BOT_USERNAME", "TIMDATE_KEY", "TIMDATE_TZ"):
        monkeypatch.delenv(k, raising=False)
    path = tmp_path / ".env"
    with pytest.raises(ConfigError):
        Settings.load(path)
    monkeypatch.setattr("timdate.config.getpass", lambda prompt: TOKEN)
    monkeypatch.setattr("builtins.input", lambda prompt: "1, 2")
    initialize(path)
    settings = Settings.load(path)
    assert settings.moderators == {1, 2}
    assert settings.username == DEFAULT_BOT and settings.token == TOKEN
    assert settings.token not in repr(settings) and settings.key not in repr(settings)
    with pytest.raises(ConfigError):
        initialize(path)
    monkeypatch.setenv("TIMDATE_KEY", "invalid")
    with pytest.raises(ConfigError):
        Settings.load(path)


@pytest.mark.parametrize("bad", ["12,a", "1,0", "3.4", "-1", "1,", str(2**52)])
def test_bad_admin_id(bad):
    with pytest.raises(ConfigError):
        parse_moderators(bad)
