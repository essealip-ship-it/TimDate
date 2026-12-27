import argparse
import asyncio
import logging
import sqlite3
import sys
from contextlib import closing

from telegram import Update
from telegram.error import InvalidToken, TelegramError

from .config import Campus, ConfigError, Settings, initialize
from .db import Store
from .engine import Engine
from .telegram_app import build, inspect_bot


def main() -> int:
    parser = argparse.ArgumentParser(description="TimDate · Тимирязевка")
    parser.add_argument("command", choices=["init", "check", "brand", "run", "demo"])
    parser.add_argument("--port", type=int, default=8765, help="Порт локального демо")
    parser.add_argument("--open", action="store_true", help="Открыть демо в браузере")
    args = parser.parse_args()
    # HTTP client and bot exceptions may embed the request URL, including the token.
    logging.basicConfig(level=logging.CRITICAL + 1)
    logging.getLogger("timdate").setLevel(logging.WARNING)
    try:
        if args.command == "init":
            initialize()
            return 0
        campus = Campus.load()
        if args.command == "demo":
            from .demo import serve

            serve(campus, args.port, args.open)
            return 0
        settings = Settings.load()
        if args.command in ("check", "brand"):
            asyncio.run(inspect_bot(settings.token, settings.username, args.command == "brand"))
            return 0
        if not settings.moderators:
            print(
                "Модераторы пока не заданы. Узнайте свой ID через /id и укажите его в MODERATOR_IDS."
            )
        with closing(Store(settings.database, settings.key, settings.moderators, campus)) as db:
            engine = Engine(db, settings.username, settings.zone)
            with asyncio.Runner() as runner:
                # PTB's synchronous run_polling uses the current event loop.
                runner.get_loop()
                build(settings.token, engine).run_polling(
                    allowed_updates=[Update.MESSAGE, Update.CALLBACK_QUERY],
                    close_loop=False,
                    drop_pending_updates=False,
                    bootstrap_retries=0,
                )
        return 0
    except (KeyboardInterrupt, EOFError):
        return 0
    except ConfigError as exc:
        print(str(exc), file=sys.stderr)
    except InvalidToken:
        print("Telegram отклонил токен. Проверьте его в .env.", file=sys.stderr)
    except TelegramError as exc:
        print(
            f"Ошибка Telegram ({type(exc).__name__}). Проверьте подключение и настройки бота.",
            file=sys.stderr,
        )
    except (sqlite3.Error, OSError) as exc:
        print(
            f"Ошибка доступа ({type(exc).__name__}). Проверьте путь к базе или порт демо.",
            file=sys.stderr,
        )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
