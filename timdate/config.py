"""Настройки запуска. Демо не читает ни переменные окружения, ни .env."""

import os
import re
import tomllib
from dataclasses import dataclass, field
from getpass import getpass
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from cryptography.fernet import Fernet
from dotenv import dotenv_values

DEFAULT_BOT = "timkadate_bot"
DEFAULT_TZ = "Europe/Moscow"
DEFAULT_DB = "data/timdate.sqlite3"
ALL_INSTITUTES = "Все институты"


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Campus:
    name: str
    city: str
    institutes: dict[str, str]

    @classmethod
    def load(cls, path: Path = Path("campus.toml")) -> "Campus":
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            raise ConfigError("Не удалось прочитать campus.toml.") from None
        name, city = data.get("name"), data.get("city", "")
        institutes = data.get("institutes")
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 100:
            raise ConfigError("Укажите название вуза в campus.toml.")
        if not isinstance(city, str) or len(city) > 60:
            raise ConfigError("Проверьте city в campus.toml.")
        if (
            not isinstance(institutes, dict)
            or not 1 <= len(institutes) <= 100
            or any(
                not isinstance(full, str)
                or not 1 <= len(full.strip()) <= 150
                or not 1 <= len(short.strip()) <= 36
                or short == ALL_INSTITUTES
                for short, full in institutes.items()
            )
        ):
            raise ConfigError("Проверьте список институтов в campus.toml.")
        return cls(name.strip(), city.strip(), institutes)


def validate_token(token: str) -> str:
    if not re.fullmatch(r"[1-9][0-9]{4,19}:[a-zA-Z0-9_-]{30,100}", token):
        raise ConfigError(
            "Проверьте TELEGRAM_BOT_TOKEN в .env или запустите python -m timdate init."
        )
    return token


def parse_moderators(value: str) -> frozenset[int]:
    if not value.strip():
        return frozenset()
    ids = value.split(",")
    if any(not re.fullmatch(r"[1-9][0-9]{0,15}", part.strip()) for part in ids):
        raise ConfigError("MODERATOR_IDS должен содержать числовые Telegram ID через запятую.")
    if any(int(part) >= 2**52 for part in ids):
        raise ConfigError("Слишком большой Telegram ID в MODERATOR_IDS.")
    return frozenset(map(int, ids))


@dataclass(frozen=True)
class Settings:
    token: str = field(repr=False)
    key: str = field(repr=False)
    moderators: frozenset[int] = field(repr=False)
    username: str
    database: Path
    zone: ZoneInfo

    @classmethod
    def load(cls, path: Path = Path(".env")) -> "Settings":
        env = {**dotenv_values(path, interpolate=False), **os.environ}
        token = validate_token(env.get("TELEGRAM_BOT_TOKEN") or "")
        key = env.get("TIMDATE_KEY") or ""
        try:
            Fernet(key)
        except (ValueError, TypeError):
            raise ConfigError(
                "Нужен корректный TIMDATE_KEY. Для старой базы восстановите прежний ключ."
            ) from None
        name = (env.get("BOT_USERNAME") or DEFAULT_BOT).lstrip("@")
        if not re.fullmatch(r"[A-Za-z0-9_]{2,29}bot", name, re.I):
            raise ConfigError("Проверьте BOT_USERNAME.")
        try:
            zone = ZoneInfo(env.get("TIMDATE_TZ") or DEFAULT_TZ)
        except (ZoneInfoNotFoundError, ValueError):
            raise ConfigError("Проверьте TIMDATE_TZ и установку tzdata.") from None
        return cls(
            token,
            key,
            parse_moderators(env.get("MODERATOR_IDS") or ""),
            name,
            Path(env.get("TIMDATE_DB") or DEFAULT_DB),
            zone,
        )


def initialize(path: Path = Path(".env")) -> None:
    if path.exists():
        raise ConfigError(
            "Файл .env уже есть. При смене токена замените только TELEGRAM_BOT_TOKEN."
        )
    token = validate_token(getpass("Новый токен от @BotFather (ввод скрыт) > ").strip())
    ids = parse_moderators(
        input("ID модераторов через запятую (можно указать позже через .env) > ")
    )
    key = Fernet.generate_key().decode("ascii")
    content = (
        f"TELEGRAM_BOT_TOKEN={token}\nTIMDATE_KEY={key}\n"
        f"MODERATOR_IDS={','.join(map(str, sorted(ids)))}\nBOT_USERNAME={DEFAULT_BOT}\n"
        f"TIMDATE_DB={DEFAULT_DB}\nTIMDATE_TZ={DEFAULT_TZ}\n"
    )
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as out:
        out.write(content)
    print("Настройки сохранены. Держите резервную копию TIMDATE_KEY отдельно от базы.")
