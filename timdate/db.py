"""Single-process SQLite storage. Telegram IDs never enter the database."""

import base64
import hmac
import json
import secrets
import sqlite3
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from .config import Campus, ConfigError
from .model import REASONS, Card, Period, Problem, period

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS entries(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('project', 'event', 'squad')),
    payload BLOB NOT NULL,
    created INTEGER NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('pending', 'active', 'declined', 'hidden')),
    reason TEXT NOT NULL DEFAULT '',
    starts INTEGER,
    team INTEGER REFERENCES entries(id) ON DELETE SET NULL,
    code TEXT NOT NULL UNIQUE,
    boost_until INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS catalog ON entries(status, kind, starts);
CREATE INDEX IF NOT EXISTS by_owner ON entries(owner, created);
CREATE INDEX IF NOT EXISTS by_team ON entries(team);
CREATE TABLE IF NOT EXISTS bookmarks(
    entry INTEGER REFERENCES entries(id) ON DELETE CASCADE,
    actor TEXT NOT NULL,
    PRIMARY KEY (entry, actor)
);
CREATE TABLE IF NOT EXISTS participants(
    entry INTEGER REFERENCES entries(id) ON DELETE CASCADE,
    actor TEXT NOT NULL,
    joined INTEGER NOT NULL,
    referred INTEGER NOT NULL,
    PRIMARY KEY (entry, actor)
);
CREATE TABLE IF NOT EXISTS votes(
    entry INTEGER REFERENCES entries(id) ON DELETE CASCADE,
    actor TEXT NOT NULL,
    month INTEGER NOT NULL,
    stamp INTEGER NOT NULL,
    PRIMARY KEY (entry, actor, month)
);
CREATE INDEX IF NOT EXISTS vote_times ON votes(stamp, entry);
CREATE TABLE IF NOT EXISTS reports(
    entry INTEGER REFERENCES entries(id) ON DELETE CASCADE,
    actor TEXT NOT NULL,
    reason TEXT NOT NULL,
    reviewed INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (entry, actor)
);
CREATE INDEX IF NOT EXISTS open_reports ON reports(reviewed, entry);
PRAGMA user_version=1;
"""
AWARD_SCHEMA = """
CREATE TABLE IF NOT EXISTS awards(
    first_second INTEGER NOT NULL,
    until_second INTEGER NOT NULL,
    entry INTEGER REFERENCES entries(id) ON DELETE SET NULL,
    recorded_at INTEGER NOT NULL,
    PRIMARY KEY (first_second, until_second)
);
PRAGMA user_version=2;
"""
REVISION_SCHEMA = """
BEGIN IMMEDIATE;
ALTER TABLE entries ADD COLUMN origin INTEGER REFERENCES entries(id) ON DELETE CASCADE;
ALTER TABLE entries ADD COLUMN revision INTEGER NOT NULL DEFAULT 0;
CREATE INDEX entry_origin ON entries(origin);
CREATE UNIQUE INDEX one_pending_revision ON entries(origin)
    WHERE origin IS NOT NULL AND status='pending';
CREATE TABLE notices(
    actor TEXT NOT NULL,
    entry INTEGER NOT NULL REFERENCES entries(id) ON DELETE CASCADE,
    stamp INTEGER NOT NULL,
    PRIMARY KEY (actor,entry)
);
CREATE INDEX notice_entry ON notices(entry);
PRAGMA user_version=3;
COMMIT;
"""
MISSING = "Эта публикация уже недоступна."
BOOST_SECONDS = 6 * 3600
MAX_BOOST = 3 * 86400


@dataclass(frozen=True)
class Entry:
    id: int
    owner: str
    card: Card
    status: str
    reason: str
    code: str
    boost_until: int
    origin: int | None
    revision: int

    def public(self, now: datetime) -> bool:
        return self.status == "active" and (
            not self.card.starts or self.card.starts > now.timestamp()
        )


@dataclass(frozen=True)
class Stats:
    saved: bool
    joined: bool
    voted: bool
    people: int
    referrals: int
    votes: int
    reports: int


@dataclass(frozen=True)
class Page:
    items: list[Entry]
    total: int
    index: int
    pages: int


class Store:
    def __init__(
        self, path: str | Path, key: str, moderators: frozenset[int], campus: Campus
    ) -> None:
        self.campus = campus
        self.cipher = Fernet(key)
        self._salt = hmac.digest(base64.urlsafe_b64decode(key), b"timdate:actor:v1", "sha256")
        self.mods = frozenset(self.actor(uid) for uid in moderators)
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        try:
            self.db.execute("PRAGMA foreign_keys=ON")
            self.db.execute("PRAGMA secure_delete=ON")
            version = self.db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 1, 2, 3):
                raise ConfigError("Версия базы новее приложения.")
            if version == 0:
                self.db.executescript(SCHEMA)
            with self.db:
                self.db.execute(
                    "INSERT OR IGNORE INTO meta VALUES('check', ?)",
                    (self.cipher.encrypt(b"timdate:1"),),
                )
                check = self.db.execute("SELECT v FROM meta WHERE k='check'").fetchone()
                if self.cipher.decrypt(check[0]) != b"timdate:1":
                    raise InvalidToken
            if version < 2:
                self.db.executescript(AWARD_SCHEMA)
            if version < 3:
                self.db.executescript(REVISION_SCHEMA)
        except InvalidToken:
            self.close()
            raise ConfigError("База зашифрована другим ключом. Восстановите TIMDATE_KEY.") from None
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        self.db.close()

    def actor(self, user_id: int) -> str:
        return hmac.digest(self._salt, str(user_id).encode(), "sha256").hex()

    def _moderator(self, actor: str) -> None:
        if actor not in self.mods:
            raise Problem("Доступно только модераторам.")

    def _entry(self, row: sqlite3.Row) -> Entry:
        data = json.loads(self.cipher.decrypt(row["payload"]))
        card = Card(**data, team=row["team"])
        return Entry(
            row["id"],
            row["owner"],
            card,
            row["status"],
            row["reason"],
            row["code"],
            row["boost_until"],
            row["origin"],
            row["revision"],
        )

    def get(self, actor: str, number: int, now: datetime, *, public: bool = False) -> Entry:
        row = self.db.execute("SELECT * FROM entries WHERE id=?", (number,)).fetchone()
        if row is None:
            raise Problem(MISSING)
        item = self._entry(row)
        if not item.public(now) and (public or actor != item.owner and actor not in self.mods):
            raise Problem(MISSING)
        return item

    def shared(self, code: str, now: datetime) -> Entry:
        row = self.db.execute("SELECT id FROM entries WHERE code=?", (code,)).fetchone()
        if not row:
            raise Problem(MISSING)
        return self.get("", row[0], now, public=True)

    def verify_squad(self, team: int | None, now: datetime) -> None:
        if not team:
            return
        try:
            item = self.get("", team, now, public=True)
            if item.card.kind == "squad":
                return
        except Problem:
            pass
        raise Problem("Студотряд недоступен. Выбери другой отряд или убери привязку.")

    def pending_edit(self, number: int) -> int | None:
        row = self.db.execute(
            "SELECT id FROM entries WHERE origin=? AND status='pending'", (number,)
        ).fetchone()
        return int(row[0]) if row else None

    def submit(
        self,
        actor: str,
        raw: dict[str, str],
        now: datetime,
        *,
        origin: int | None = None,
        revision: int = 0,
    ) -> int:
        card = Card.validate(raw, now, self.campus)
        self.verify_squad(card.team, now)
        fields = asdict(card)
        fields.pop("team")
        payload = self.cipher.encrypt(json.dumps(fields, ensure_ascii=False).encode())
        with self.db:
            if origin is not None:
                current = self.get(actor, origin, now)
                if (
                    current.owner != actor
                    or current.status != "active"
                    or current.card.kind != card.kind
                    or current.revision != revision
                ):
                    raise Problem(
                        "Карточка изменилась. Открой актуальную версию из «Моих публикаций»."
                    )
                if current.card == card:
                    raise Problem("Изменений нет. Исправь хотя бы одно поле.")
                if self.pending_edit(origin):
                    raise Problem("Правки этой карточки уже на проверке.")
            count = self.db.execute(
                "SELECT COUNT(*) FROM entries WHERE owner=? AND status='pending'", (actor,)
            ).fetchone()[0]
            if count >= 3:
                raise Problem("Уже три публикации на проверке. Дождись решения или удали одну.")
            cur = self.db.execute(
                """INSERT INTO entries(owner,kind,payload,created,status,starts,team,code,origin,revision)
                   VALUES(?,?,?,?,'pending',?,?,?,?,?)""",
                (
                    actor,
                    card.kind,
                    payload,
                    int(now.timestamp()),
                    card.starts,
                    card.team,
                    secrets.token_urlsafe(12),
                    origin,
                    revision,
                ),
            )
            assert cur.lastrowid is not None
            return cur.lastrowid

    def _approve_edit(self, edit: Entry, now: datetime) -> None:
        """Replace only the approved content, keeping the original public ID and relations."""
        target = edit.origin
        changed = self.db.execute(
            """UPDATE entries
               SET payload=(SELECT payload FROM entries WHERE id=? AND status='pending'),
                   starts=?, team=?, revision=revision+1
               WHERE id=? AND status='active' AND owner=? AND kind=? AND revision=?""",
            (
                edit.id,
                edit.card.starts,
                edit.card.team,
                target,
                edit.owner,
                edit.card.kind,
                edit.revision,
            ),
        )
        if not changed.rowcount:
            raise Problem("Карточка уже изменилась или снята с публикации.")
        self.db.execute("DELETE FROM entries WHERE origin=?", (target,))
        self.db.execute("DELETE FROM reports WHERE entry=? AND reviewed=1", (target,))
        self.db.execute(
            """INSERT OR REPLACE INTO notices(actor,entry,stamp)
               SELECT actor,?,? FROM (
                   SELECT actor FROM participants WHERE entry=? AND joined=1
                   UNION SELECT actor FROM bookmarks WHERE entry=?
                   UNION SELECT ? AS actor
               )""",
            (target, int(now.timestamp()), target, target, edit.owner),
        )

    def unread(self, actor: str, now: datetime) -> int:
        row = self.db.execute(
            """SELECT COUNT(*) FROM notices n JOIN entries e ON n.entry=e.id
               WHERE n.actor=? AND (e.owner=? OR
                     (e.status='active' AND (e.starts IS NULL OR e.starts>?)))""",
            (actor, actor, int(now.timestamp())),
        ).fetchone()
        return int(row[0])

    def read(self, actor: str, number: int) -> None:
        with self.db:
            self.db.execute("DELETE FROM notices WHERE actor=? AND entry=?", (actor, number))

    def moderate(
        self, actor: str, number: int, now: datetime, action: str, reason: str = ""
    ) -> None:
        self._moderator(actor)
        with self.db:
            item = self.get(actor, number, now)
            if action in ("approve", "decline"):
                if item.status != "pending":
                    raise Problem("Заявку уже рассмотрели.")
                old, new = "pending", "active" if action == "approve" else "declined"
                if action == "approve":
                    self.verify_squad(item.card.team, now)
                    if item.card.starts and item.card.starts <= now.timestamp():
                        raise Problem("Событие уже началось. Верни заявку на доработку.")
                    if item.origin is not None:
                        self._approve_edit(item, now)
                        return
            elif action == "hide":
                old, new = "active", "hidden"
            elif action == "dismiss":
                if item.status != "active":
                    raise Problem("Жалоба уже закрыта.")
                self.db.execute("UPDATE reports SET reviewed=1 WHERE entry=?", (number,))
                return
            else:
                raise Problem("Неизвестное действие.")
            if new in ("declined", "hidden") and reason not in REASONS:
                raise Problem("Укажи причину решения.")
            changed = self.db.execute(
                "UPDATE entries SET status=?,reason=? WHERE id=? AND status=?",
                (new, reason if new != "active" else "", number, old),
            )
            if changed.rowcount != 1:
                raise Problem("Заявку уже рассмотрели.")
            if new == "hidden":
                self.db.execute("UPDATE reports SET reviewed=1 WHERE entry=?", (number,))
                self.db.execute("UPDATE entries SET team=NULL WHERE team=?", (number,))
                self.db.execute("DELETE FROM entries WHERE origin=?", (number,))
                self.db.execute("DELETE FROM notices WHERE entry=?", (number,))
            self.db.execute(
                "INSERT OR REPLACE INTO notices(actor,entry,stamp) VALUES(?,?,?)",
                (item.owner, number, int(now.timestamp())),
            )

    def remove(self, actor: str, number: int) -> None:
        with self.db:
            if not self.db.execute(
                "DELETE FROM entries WHERE id=? AND owner=?", (number, actor)
            ).rowcount:
                raise Problem(MISSING)

    def erase(self, actor: str) -> None:
        with self.db:
            self.db.execute("DELETE FROM entries WHERE owner=?", (actor,))
            for table in ("participants", "bookmarks", "votes", "reports", "notices"):
                self.db.execute(f"DELETE FROM {table} WHERE actor=?", (actor,))

    def catalog(
        self,
        actor: str,
        source: str,
        now: datetime,
        filters: dict[str, str] | None = None,
    ) -> list[Entry]:
        return self.page(actor, source, now, filters, size=None).items

    def page(
        self,
        actor: str,
        source: str,
        now: datetime,
        filters: dict[str, str] | None = None,
        index: int = 0,
        size: int | None = 5,
    ) -> Page:
        """Page in SQL unless matching requires inspecting encrypted text."""
        args: list[Any] = []
        order_args: list[int | str] = []
        order = "id DESC"
        if source == "mine":
            where = "owner=?"
            args.append(actor)
        elif source == "updates":
            where = """id IN (SELECT entry FROM notices WHERE actor=?)
                        AND (owner=? OR (status='active' AND (starts IS NULL OR starts>?)))"""
            args.extend((actor, actor, int(now.timestamp())))
            order = "(SELECT stamp FROM notices WHERE entry=entries.id AND actor=?) DESC,id DESC"
            order_args.append(actor)
        elif source in ("pending", "reports"):
            self._moderator(actor)
            where = (
                "status='pending'"
                if source == "pending"
                else ("status='active' AND id IN (SELECT entry FROM reports WHERE reviewed=0)")
            )
            order = "id"
        else:
            where = "status='active' AND (starts IS NULL OR starts>?)"
            args.append(int(now.timestamp()))
            if source in ("project", "event", "squad"):
                where += " AND kind=?"
                args.append(source)
                if source == "event":
                    order = "starts, id"
                else:
                    order = "CASE WHEN boost_until>? THEN boost_until ELSE 0 END DESC, id DESC"
                    order_args.append(int(now.timestamp()))
            elif source == "saved":
                where += " AND id IN (SELECT entry FROM bookmarks WHERE actor=?)"
                args.append(actor)
            elif source == "joined":
                where += " AND id IN (SELECT entry FROM participants WHERE actor=? AND joined=1)"
                order = "starts IS NULL, starts, id DESC"
                args.append(actor)
            elif source == "team":
                if not filters or not filters.get("team"):
                    raise Problem(MISSING)
                where += " AND team=?"
                args.append(int(filters["team"]))
            else:
                raise Problem("Такой подборки нет.")
        selection = f"FROM entries WHERE {where} ORDER BY {order}"
        conditions = dict(filters or {})
        if source == "team":
            conditions.pop("team", None)
        if conditions:
            rows = self.db.execute("SELECT * " + selection, [*args, *order_args])
            matches = [
                item for row in rows if (item := self._entry(row)).card.matches(conditions, now)
            ]
            total = len(matches)
        elif size is None:
            rows = self.db.execute("SELECT * " + selection, [*args, *order_args])
            all_items = [self._entry(row) for row in rows]
            return Page(all_items, len(all_items), 0, 1)
        else:
            total = self.db.execute(f"SELECT COUNT(*) FROM entries WHERE {where}", args).fetchone()[
                0
            ]
        if size is None:
            size = max(1, total)
        pages = max(1, (total + size - 1) // size)
        index = min(max(0, index), pages - 1)
        offset = index * size
        if conditions:
            items = matches[offset : offset + size]
        else:
            # Keep encrypted BLOBs out of SQLite's temporary sort for promoted boards.
            if source in ("project", "squad"):
                ids = self.db.execute(
                    "SELECT id " + selection + " LIMIT ? OFFSET ?",
                    [*args, *order_args, size, offset],
                )
                items = [self.get(actor, row[0], now, public=True) for row in ids]
            else:
                rows = self.db.execute(
                    "SELECT * " + selection + " LIMIT ? OFFSET ?",
                    [*args, *order_args, size, offset],
                )
                items = [self._entry(row) for row in rows]
        return Page(items, total, index, pages)

    def stats(self, actor: str, number: int, now: datetime) -> Stats:
        self.get(actor, number, now)
        row = self.db.execute(
            """SELECT
              EXISTS(SELECT 1 FROM bookmarks WHERE entry=:n AND actor=:a),
              EXISTS(SELECT 1 FROM participants WHERE entry=:n AND actor=:a AND joined=1),
              EXISTS(SELECT 1 FROM votes WHERE entry=:n AND actor=:a AND month=:m),
              (SELECT COUNT(*) FROM participants WHERE entry=:n AND joined=1),
              (SELECT COUNT(*) FROM participants WHERE entry=:n AND referred=1),
              (SELECT COUNT(*) FROM votes WHERE entry=:n AND month=:m),
              (SELECT COUNT(*) FROM reports WHERE entry=:n AND reviewed=0)""",
            {"n": number, "a": actor, "m": period(now).start},
        ).fetchone()
        return Stats(*row)

    def bookmark(self, actor: str, number: int, now: datetime, enable: bool) -> None:
        self.get(actor, number, now, public=True)
        with self.db:
            self.db.execute(
                "INSERT OR IGNORE INTO bookmarks VALUES(?,?)"
                if enable
                else "DELETE FROM bookmarks WHERE entry=? AND actor=?",
                (number, actor),
            )

    def vote(self, actor: str, number: int, now: datetime, enable: bool) -> None:
        item = self.get(actor, number, now, public=True)
        if actor == item.owner or item.card.kind == "event":
            raise Problem("Поддерживать можно другие проекты и отряды.")
        month = period(now).start
        with self.db:
            if enable:
                self.db.execute(
                    "INSERT OR IGNORE INTO votes VALUES(?,?,?,?)",
                    (number, actor, month, int(now.timestamp())),
                )
            else:
                self.db.execute(
                    "DELETE FROM votes WHERE entry=? AND actor=? AND month=?",
                    (number, actor, month),
                )

    def participate(
        self, actor: str, number: int, now: datetime, enable: bool, code: str = ""
    ) -> bool:
        item = self.get(actor, number, now, public=True)
        if item.owner == actor:
            raise Problem("Это твоя публикация.")
        referral = enable and item.card.kind != "event" and hmac.compare_digest(code, item.code)
        with self.db:
            if not enable:
                self.db.execute(
                    "UPDATE participants SET joined=0 WHERE entry=? AND actor=?", (number, actor)
                )
                return False
            first = self.db.execute(
                "INSERT OR IGNORE INTO participants VALUES(?,?,1,?)", (number, actor, referral)
            ).rowcount
            if not first:
                self.db.execute(
                    "UPDATE participants SET joined=1 WHERE entry=? AND actor=?", (number, actor)
                )
            elif referral:
                stamp = int(now.timestamp())
                self.db.execute(
                    """UPDATE entries SET boost_until=MIN(MAX(boost_until,?)+?,?) WHERE id=?""",
                    (stamp, BOOST_SECONDS, stamp + MAX_BOOST, number),
                )
                return True
        return False

    def report(self, actor: str, number: int, now: datetime, reason: str) -> None:
        item = self.get(actor, number, now, public=True)
        if reason not in REASONS or actor == item.owner:
            raise Problem("Проверь причину жалобы.")
        with self.db:
            self.db.execute(
                "INSERT OR IGNORE INTO reports(entry,actor,reason) VALUES(?,?,?)",
                (number, actor, reason),
            )

    def reasons(self, actor: str, number: int) -> list[str]:
        self._moderator(actor)
        rows = self.db.execute(
            "SELECT DISTINCT reason FROM reports WHERE entry=? AND reviewed=0", (number,)
        )
        return [row[0] for row in rows]

    def ranking(self, interval: Period) -> list[tuple[Entry, int]]:
        rows = self.db.execute(
            """SELECT e.*, COUNT(*) AS score FROM entries AS e JOIN votes AS v ON v.entry=e.id
               WHERE e.status='active' AND e.kind!='event' AND v.stamp>=? AND v.stamp<?
               GROUP BY e.id ORDER BY score DESC, MIN(v.stamp), e.id LIMIT 10""",
            (interval.start, interval.end),
        )
        return [(self._entry(row), row["score"]) for row in rows]

    def award_title(self, interval: Period) -> str | None:
        row = self.db.execute(
            """SELECT e.payload FROM awards a LEFT JOIN entries e
               ON e.id=a.entry AND e.status='active'
               WHERE first_second=? AND until_second=?""",
            (interval.start, interval.end),
        ).fetchone()
        if row is None:
            return None
        if row[0] is None:
            return "Публикация недоступна"
        return str(json.loads(self.cipher.decrypt(row[0]))["title"])

    def record_award(self, actor: str, now: datetime, interval: Period, winner: int) -> None:
        """Record a manual award only. No payments, gifts or Telegram billing calls."""
        self._moderator(actor)
        if interval not in (period(now, False, True), period(now, True, True)):
            raise Problem("Отметку можно поставить только за предыдущий месяц или сезон.")
        with self.db:
            ranked = self.ranking(interval)
            if not ranked or ranked[0][0].id != winner:
                raise Problem("Итоги изменились. Проверь топ заново.")
            if not self.db.execute(
                "INSERT OR IGNORE INTO awards VALUES(?, ?, ?, ?)",
                (interval.start, interval.end, winner, int(now.timestamp())),
            ).rowcount:
                raise Problem("Вручение за этот период уже отмечено.")
