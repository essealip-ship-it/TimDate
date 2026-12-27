"""Local Telegram preview. No .env file, network Bot API or production database."""

import json
import webbrowser
from dataclasses import asdict
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from cryptography.fernet import Fernet

from .config import ALL_INSTITUTES, DEFAULT_TZ, Campus
from .db import Store
from .engine import Engine
from .model import DATETIME_FORMAT, period
from .ui import Screen

ASSETS = Path(__file__).parent / "assets"
STATIC = {
    "/": ("demo.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/avatar.jpg": ("avatar.jpg", "image/jpeg"),
    "/field.svg": ("field.svg", "image/svg+xml"),
}
ROLES = {"student": 101, "moderator": 201}
DEMO_NAME = "local_preview_bot"


def sample_engine(campus: Campus) -> Engine:
    """All sample announcements are fictitious and only exist in memory."""
    store = Store(
        ":memory:", Fernet.generate_key().decode(), frozenset({ROLES["moderator"]}), campus
    )
    engine = Engine(store, DEMO_NAME, ZoneInfo(DEFAULT_TZ))
    now = datetime.now(engine.zone)
    mod = store.actor(ROLES["moderator"])
    institutes = list(campus.institutes)

    def publish(
        uid: int,
        title: str,
        direction: str,
        vibe: str,
        venue: str,
        body: str,
        *,
        kind: str = "project",
        institute: int | None = None,
        votes: int = 0,
        days: int = 0,
        team: int | None = None,
        track: str = "",
        audience: str = "Все курсы",
        pending: bool = False,
    ) -> int:
        date = (now + timedelta(days=days)).replace(hour=17, minute=30).strftime(DATETIME_FORMAT)
        raw = {
            "kind": kind,
            "title": title,
            "direction": direction,
            "vibe": vibe,
            "venue": venue,
            "body": body,
            "mode": "Очно" if venue else "Онлайн",
            "track": track,
            "audience": audience,
            "institute": institutes[institute % len(institutes)]
            if institute is not None
            else ALL_INSTITUTES,
            "team": str(team or ""),
            "when": date,
        }
        published = now - timedelta(days=200) if votes else now
        n = store.submit(store.actor(uid), raw, published)
        if not pending:
            store.moderate(mod, n, published, "approve")
            for i in range(votes):
                store.vote(store.actor(500 + i), n, now, True)
            for season in (False, True):
                last = period(now, season=season, previous=True)
                prior = datetime.fromtimestamp(last.end - 86400, engine.zone)
                for i in range(votes // 2):
                    store.vote(store.actor(600 + i), n, prior, True)
        return n

    club = publish(
        1,
        "Зелёный цех",
        "Экология",
        "Эксперименты",
        "Учебная теплица",
        "Вместе ухаживаем за растениями и ведём дневник наблюдений. Вводное занятие для новых участников — каждую среду в 16 часов.",
        kind="squad",
        votes=9,
    )
    publish(
        2,
        "Кампус в эфире",
        "Медиа",
        "Драйв",
        "Студенческий медиацентр",
        "Записываем истории об учёбе и студенческих инициативах. На открытой планёрке по вторникам распределяем роли.",
        kind="squad",
        votes=4,
    )
    publish(
        3,
        "Атлас городских деревьев",
        "IT",
        "На результат",
        "Лаборатория данных",
        "Собираем интерактивную карту деревьев кампуса. Приходи на общий разбор данных в пятницу в 17 часов.",
        institute=7,
        votes=12,
    )
    publish(
        4,
        "Оркестр повседневных звуков",
        "Музыка",
        "Эксперименты",
        "Музыкальная аудитория",
        "Делаем звуковую карту вуза. Приноси свои записи шуршания листьев и дождя на общую репетицию в четверг.",
        track="Студия полевых записей — После дождя",
        votes=7,
    )
    publish(
        5,
        "Ботанический скетчбук",
        "ИЗО и дизайн",
        "Спокойно",
        "Читальный зал",
        "Рисуем семена и соцветия под лупой. Встречаемся по четвергам в 16 часов, бумага и карандаши уже есть.",
        institute=4,
        votes=14,
        audience="1 курс",
    )
    film = publish(
        6,
        "Теплица в кадре",
        "Видеосъёмка",
        "С нуля",
        "Павильон теплицы",
        "Снимаем короткий фильм о том, как семя становится деревом. Нужны операторы и монтажёры. Первая открытая встреча — во вторник после пар.",
        institute=0,
        team=club,
        votes=18,
    )
    publish(
        7,
        "Открытая мастерская гербария",
        "Агрономия",
        "Спокойно",
        "Ботанический зал",
        "Учимся собирать и подписывать учебные образцы. Материалы выдаём на месте. Вход для всех курсов.",
        kind="event",
        team=club,
        days=1,
    )
    publish(
        8,
        "Показ короткого метра",
        "Видеосъёмка",
        "Драйв",
        "Актовый зал",
        "Смотрим работы студенческих съёмочных групп и обсуждаем монтаж. Сбор у входа за десять минут до показа.",
        kind="event",
        days=3,
    )
    workshop = publish(
        ROLES["student"],
        "Разбор данных урожайности",
        "Наука",
        "По плану",
        "Компьютерный класс",
        "Открытый практикум. На примерах разбираем, как визуализировать результаты полевых экспериментов.",
        kind="event",
        days=9,
        institute=6,
    )
    store.read(store.actor(ROLES["student"]), workshop)
    publish(
        10,
        "Лаборатория печати листьями",
        "ИЗО и дизайн",
        "С нуля",
        "Мастерская дизайна",
        "Готовим серию открыток для студенческого фестиваля. Будем печатать силуэты на бумаге. Материалы уже в мастерской.",
        pending=True,
    )
    store.bookmark(store.actor(ROLES["student"]), film, now, True)
    return engine


class Demo:
    def __init__(self, campus: Campus):
        self.campus = campus
        self.engine = sample_engine(campus)

    def chat(self, data: dict[str, Any]) -> dict[str, Any]:
        role, text, callback = data.get("role"), data.get("text"), data.get("callback")
        if not isinstance(role, str) or role not in ROLES:
            raise ValueError
        if sum(v is not None for v in (text, callback)) != 1 or any(
            v is not None and (not isinstance(v, str) or len(v) > 4096) for v in (text, callback)
        ):
            raise ValueError
        if data.get("reset") is True:
            new_engine = sample_engine(self.campus)
            self.engine.store.close()
            self.engine = new_engine
        page = self.engine.handle(ROLES[role], text=text, callback=callback)
        # Sample referral links have no real Telegram target.
        if f"t.me/{DEMO_NAME}" in page.text:
            page = Screen(
                page.text.replace(f"https://t.me/{DEMO_NAME}?start=", "Демо · /start "),
                [[b for b in row if not b.url] for row in page.rows if any(not b.url for b in row)],
            )
        return asdict(page)


class PreviewServer(HTTPServer):
    def __init__(self, campus: Campus, port: int):
        if not 0 <= port <= 65535:
            raise OSError("Некорректный порт")
        super().__init__(("127.0.0.1", port), Handler)
        self.demo = Demo(campus)
        self.address = f"127.0.0.1:{self.server_port}"

    def server_close(self) -> None:
        if hasattr(self, "demo"):
            self.demo.engine.store.close()
        super().server_close()


class Handler(BaseHTTPRequestHandler):
    server: PreviewServer
    timeout = 3

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send(self, body: bytes, mime: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
        )
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.headers.get("Host") != self.server.address or self.path not in STATIC:
            self.send_error(404)
            return
        name, mime = STATIC[self.path]
        self._send((ASSETS / name).read_bytes(), mime)

    def do_POST(self) -> None:
        if (
            self.path != "/chat"
            or self.headers.get("Host") != self.server.address
            or self.headers.get("Origin") != f"http://{self.server.address}"
            or self.headers.get_content_type() != "application/json"
        ):
            self.send_error(403)
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 20000:
                raise ValueError
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict):
                raise ValueError
            result = self.server.demo.chat(body)
        except (ValueError, RecursionError):
            self.send_error(400)
            return
        self._send(
            json.dumps(result, ensure_ascii=False).encode(), "application/json; charset=utf-8"
        )


def serve(campus: Campus, port: int, open_browser: bool) -> None:
    with PreviewServer(campus, port) as server:
        url = f"http://{server.address}/"
        print(f"Демо TimDate · {url} · Ctrl+C для остановки", flush=True)
        if open_browser:
            webbrowser.open(url)
        server.serve_forever()
