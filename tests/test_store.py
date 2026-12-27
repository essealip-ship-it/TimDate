from datetime import datetime, timedelta

import pytest
from cryptography.fernet import Fernet

from timdate.config import ALL_INSTITUTES, ConfigError
from timdate.db import BOOST_SECONDS, MAX_BOOST, Store
from timdate.model import REASONS, Card, Problem, clean_field, period


def test_campus(campus):
    assert "Тимирязева" in campus.name and len(campus.institutes) == 9
    assert "Костякова" in campus.institutes["Мелиорация и строительство"]
    assert "Горячкина" in campus.institutes["Механика и энергетика"]


@pytest.mark.parametrize(
    "month,day,start,end",
    [
        (1, 1, (2025, 9), (2026, 3)),
        (2, 28, (2025, 9), (2026, 3)),
        (3, 1, (2026, 3), (2026, 9)),
        (8, 31, (2026, 3), (2026, 9)),
        (9, 1, (2026, 9), (2027, 3)),
        (12, 31, (2026, 9), (2027, 3)),
    ],
)
def test_seasons(now, month, day, start, end):
    date = now.replace(month=month, day=day)
    season = period(date, season=True)
    assert season.start == datetime(*start, 1, tzinfo=now.tzinfo).timestamp()
    assert season.end == datetime(*end, 1, tzinfo=now.tzinfo).timestamp()
    assert period(date, season=True, previous=True).end == season.start
    assert period(date, previous=True).end == period(date).start


@pytest.mark.parametrize(
    "bad",
    [
        "@someone",
        "пишите 8(999) 123 45 67",
        "здесь t.me/bot",
        "hTTps://bad.site",
        "TG://resolve",
        "user＠example",
        "открой test.рф",
        "скрыт\u200bый символ",
        "t . me/crew",
    ],
)
def test_contact_rejected(bad):
    with pytest.raises(Problem):
        clean_field("title", bad)


def test_validation(raw, now, campus):
    for changes in (
        dict(kind="people"),
        dict(institute="Чужой вуз"),
        dict(direction=""),
        dict(venue=""),
        dict(kind="squad", team="1"),
        dict(body="мало"),
    ):
        with pytest.raises(Problem):
            Card.validate({**raw, **changes}, now, campus)
    assert Card.validate({**raw, "mode": "Онлайн"}, now, campus).venue == ""
    assert Card.validate(raw, now, campus).draft(now.tzinfo)["title"] == raw["title"]


def test_access_and_moderation(db, raw, now):
    owner, reader, mod = map(db.actor, (1, 2, 9))
    n = db.submit(owner, raw, now)
    assert not db.catalog(reader, "project", now)
    assert db.catalog(owner, "mine", now)[0].id == n
    assert len(db.catalog(mod, "pending", now)) == 1
    code = db.get(owner, n, now).code
    for attempt in [
        lambda: db.catalog(reader, "pending", now),
        lambda: db.get(reader, n, now),
        lambda: db.moderate(reader, n, now, "approve"),
        lambda: db.shared(code, now),
        lambda: db.vote(reader, n, now, True),
        lambda: db.remove(reader, n),
        lambda: db.report(reader, n, now, REASONS[0]),
        lambda: db.participate(reader, n, now, True),
        lambda: db.moderate(mod, n, now, "decline", "invalid"),
    ]:
        with pytest.raises(Problem):
            attempt()
    db.moderate(mod, n, now, "decline", REASONS[-1])
    with pytest.raises(Problem):
        db.moderate(db.actor(10), n, now, "approve")
    assert db.get(owner, n, now).reason == REASONS[-1]
    with pytest.raises(Problem):
        db.get(reader, n, now)


def test_pending_limit_and_delete(db, raw, now):
    actor = db.actor(1)
    ids = [db.submit(actor, raw, now) for _ in range(3)]
    with pytest.raises(Problem):
        db.submit(actor, raw, now)
    db.remove(actor, ids[0])
    assert db.submit(actor, raw, now) > ids[-1]


def test_catalog_combinations(db, publish, now):
    a = publish()
    b = publish(audience="Все курсы", institute=ALL_INSTITUTES, vibe="Драйв")
    who = db.actor(2)
    assert db.catalog(
        who, "project", now, {"audience": "1 курс", "institute": "Агробиотехнологии"}
    ) == [b]
    assert db.catalog(
        who, "project", now, {"audience": "2 курс", "institute": a.card.institute}
    ) == [b, a]
    assert db.catalog(who, "project", now, {"q": "САД  съемКа", "vibe": "С нуля"}) == [a]
    assert not db.catalog(who, "project", now, {"q": "%_' or 1=1 --"})
    assert not db.catalog(who, "project", now, {"direction": "IT"})


def test_calendar(db, now, publish, raw):
    actor = db.actor(2)
    late = publish(kind="event", when="05.01.2027 16:00")
    early = publish(kind="event", when="31.12.2026 23:59")
    assert db.catalog(actor, "event", now) == [early, late]
    assert db.catalog(actor, "event", now, {"days": "1"}) == [early]
    assert db.catalog(actor, "event", now, {"days": "7"}) == [early, late]
    with pytest.raises(Problem):
        db.vote(actor, late.id, now, True)
    with pytest.raises(Problem):
        db.submit(actor, {**raw, "kind": "event", "when": "31.12.2026 23:55"}, now)
    n = db.submit(actor, {**raw, "kind": "event", "when": "31.12.2026 23:57"}, now)
    future = now + timedelta(minutes=4)
    with pytest.raises(Problem):
        db.moderate(db.actor(9), n, future, "approve")
    assert db.catalog(actor, "event", future) == [late]
    with pytest.raises(Problem):
        db.shared(early.code, future)


def test_team_links_and_reports(db, publish, now):
    who, mod = map(db.actor, (3, 9))
    org = publish(kind="squad")
    project = publish(team=str(org.id))
    assert db.catalog(who, "team", now, {"team": str(org.id)}) == [project]
    with pytest.raises(Problem):
        publish(team=str(project.id))
    for _ in range(2):
        db.report(who, org.id, now, REASONS[2])
    assert db.catalog(mod, "reports", now) == [org]
    assert db.reasons(mod, org.id) == [REASONS[2]]
    assert db.stats(mod, org.id, now).reports == 1
    db.moderate(mod, org.id, now, "dismiss")
    assert not db.catalog(mod, "reports", now)
    db.moderate(mod, org.id, now, "hide", REASONS[-1])
    assert db.get(who, project.id, now).card.team is None
    with pytest.raises(Problem):
        db.shared(org.code, now)


def test_votes_are_monthly(db, publish, now):
    project = publish()
    who = db.actor(3)
    with pytest.raises(Problem):
        db.vote(project.owner, project.id, now, True)
    for _ in range(2):
        db.vote(who, project.id, now, True)
    later = now + timedelta(minutes=5)
    assert db.ranking(period(later, previous=True)) == [(project, 1)]
    assert not db.ranking(period(later))
    db.vote(who, project.id, later, True)
    assert db.ranking(period(later, season=True)) == [(project, 2)]
    db.vote(who, project.id, later, False)
    assert db.ranking(period(later, season=True)) == [(project, 1)]
    assert db.stats(who, project.id, now).votes == 1


def test_referral_boost(db, publish, now):
    project = publish()
    recent = publish(title="Поздняя заявка")
    who = db.actor(2)
    with pytest.raises(Problem):
        db.participate(project.owner, project.id, now, True, project.code)
    assert not db.participate(who, project.id, now, True, "wrong")
    assert not db.participate(who, project.id, now, True, project.code)
    assert db.catalog(who, "project", now)[0] == recent
    other = db.actor(3)
    assert db.participate(other, project.id, now, True, project.code)
    db.participate(other, project.id, now, False)
    assert not db.participate(other, project.id, now, True, project.code)
    assert db.get(other, project.id, now).boost_until == now.timestamp() + BOOST_SECONDS
    assert db.catalog(who, "project", now)[0].id == project.id
    assert db.catalog(who, "project", now + timedelta(seconds=BOOST_SECONDS))[0].id == recent.id
    for uid in range(100, 120):
        db.participate(db.actor(uid), project.id, now, True, project.code)
    assert db.get(who, project.id, now).boost_until == now.timestamp() + MAX_BOOST
    assert not db.ranking(period(now))


def test_erase(db, publish, now):
    item = publish()
    actor = db.actor(3)
    db.bookmark(actor, item.id, now, True)
    db.vote(actor, item.id, now, True)
    db.participate(actor, item.id, now, True, item.code)
    db.report(actor, item.id, now, REASONS[0])
    assert db.catalog(actor, "saved", now) and db.catalog(actor, "joined", now)
    db.erase(actor)
    for name in ("saved", "joined"):
        assert not db.catalog(actor, name, now)
    assert not db.ranking(period(now)) and not db.catalog(db.actor(9), "reports", now)
    db.erase(item.owner)
    assert not db.catalog(actor, "project", now)
    assert not db.db.execute("PRAGMA foreign_key_check").fetchall()


def test_encrypted_persistence(tmp_path, campus, key, raw, now):
    path = tmp_path / "test.sqlite"
    uid = 11445566778899
    with_db = Store(path, key, frozenset(), campus)
    owner = with_db.actor(uid)
    n = with_db.submit(owner, raw, now)
    with_db.close()
    assert raw["title"].encode() not in path.read_bytes()
    assert str(uid).encode() not in path.read_bytes()
    with pytest.raises(ConfigError):
        Store(path, Fernet.generate_key().decode(), frozenset(), campus)
    reopened = Store(path, key, frozenset(), campus)
    assert reopened.get(reopened.actor(uid), n, now).card.title == raw["title"]
    reopened.close()


def test_awards_only_ended_period_once(db, now, publish):
    mod, reader = db.actor(9), db.actor(3)
    item = publish()
    db.vote(reader, item.id, now, True)
    interval = period(now)
    later = now + timedelta(days=1)
    for who, when, winner in [
        (mod, now, item.id),
        (reader, later, item.id),
        (mod, later, item.id + 1),
    ]:
        with pytest.raises(Problem):
            db.record_award(who, when, interval, winner)
    db.record_award(mod, later, interval, item.id)
    with pytest.raises(Problem):
        db.record_award(mod, later, interval, item.id)
    db.moderate(mod, item.id, later, "hide", REASONS[1])
    assert db.award_title(interval) == "Публикация недоступна"


def test_paging_matches_full_catalog_without_decrypting_all(db, publish, now, monkeypatch):
    who = db.actor(4)
    items = [publish(title=f"Проект {i}") for i in range(13)]
    db.participate(who, items[0].id, now, True, items[0].code)
    all_items = db.catalog(who, "project", now)
    assert all_items[0].id == items[0].id
    reads = []
    original = db._entry

    def track(data):
        reads.append(1)
        return original(data)

    monkeypatch.setattr(db, "_entry", track)
    assert db.page(who, "project", now, index=1).items == all_items[5:10]
    assert len(reads) == 5
    assert db.page(who, "project", now, index=100).items == all_items[10:]
    assert db.page(who, "project", now, index=-1).items == all_items[:5]
    filtered = db.page(who, "project", now, {"vibe": "С нуля"}, index=1)
    assert filtered.items == all_items[5:10] and filtered.pages == 3
    assert not db.page(who, "squad", now, index=3).items
