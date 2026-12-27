from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from cryptography.fernet import Fernet

from timdate.config import DEFAULT_BOT, Campus
from timdate.db import Store

MOSCOW = ZoneInfo("Europe/Moscow")


@pytest.fixture
def now():
    return datetime(2026, 12, 31, 23, 55, tzinfo=MOSCOW)


@pytest.fixture
def campus():
    return Campus.load(Path(__file__).resolve().parents[1] / "campus.toml")


@pytest.fixture
def key():
    return Fernet.generate_key().decode()


@pytest.fixture
def db(key, campus):
    store = Store(":memory:", key, frozenset({9, 10}), campus)
    yield store
    store.close()


@pytest.fixture
def engine(db):
    from timdate.engine import Engine

    return Engine(db, DEFAULT_BOT, MOSCOW)


@pytest.fixture
def raw():
    return dict(
        kind="project",
        title="Сад в кадре",
        direction="Видеосъёмка",
        vibe="С нуля",
        mode="Очно",
        venue="Клуб кинолюбителей",
        institute="Садоводство и ландшафт",
        audience="2 курс",
        body="Снимаем короткий фильм о теплицах. Есть роли в съёмочной группе.",
    )


@pytest.fixture
def publish(db, now, raw):
    def create(owner=1, **fields):
        author, mod = db.actor(owner), db.actor(9)
        n = db.submit(author, {**raw, **fields}, now)
        db.moderate(mod, n, now, "approve")
        return db.get(author, n, now)

    return create
