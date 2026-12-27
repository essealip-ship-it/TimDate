import sqlite3
from datetime import timedelta

import pytest

from timdate.calendar_export import event_file
from timdate.db import AWARD_SCHEMA, SCHEMA, Store
from timdate.model import REASONS, Problem, period


def test_revise_private_then_apply(db, publish, now, raw):
    item = publish()
    owner = item.owner
    reader, mod, follower, stranger = map(db.actor, (2, 9, 3, 7))
    db.bookmark(reader, item.id, now, True)
    db.participate(follower, item.id, now, True, item.code)
    db.vote(reader, item.id, now, True)
    db.read(owner, item.id)
    assert db.unread(owner, now) == 0
    proposal = {**raw, "venue": "Новый кинозал"}
    for who, content in [
        (reader, proposal),
        (owner, raw),
        (owner, {**proposal, "kind": "squad"}),
    ]:
        with pytest.raises(Problem):
            db.submit(who, content, now, origin=item.id)
    edit = db.submit(owner, proposal, now, origin=item.id)
    with pytest.raises(Problem):
        db.submit(owner, proposal, now, origin=item.id)
    with pytest.raises(Problem):
        db.get(reader, edit, now)
    assert db.shared(item.code, now).card.venue == raw["venue"]
    assert db.get(mod, edit, now).origin == item.id
    assert db.pending_edit(item.id) == edit
    assert db.unread(reader, now) == 0 and db.unread(follower, now) == 0
    db.moderate(mod, edit, now, "approve")
    updated = db.shared(item.code, now)
    assert updated.id == item.id and updated.card.venue == proposal["venue"]
    assert updated.revision == 1 and updated.boost_until > now.timestamp()
    assert db.ranking(period(now)) == [(updated, 1)]
    assert db.catalog(reader, "saved", now) == db.catalog(follower, "joined", now) == [updated]
    assert db.catalog(owner, "mine", now) == [updated]
    for who in (owner, reader, follower):
        assert db.unread(who, now) == 1 and db.catalog(who, "updates", now) == [updated]
    assert not db.unread(stranger, now)
    for action in [
        lambda: db.moderate(mod, edit, now, "approve"),
        lambda: db.submit(owner, raw, now, origin=item.id, revision=0),
    ]:
        with pytest.raises(Problem):
            action()
    db.read(reader, item.id)
    assert not db.catalog(reader, "updates", now)
    db.erase(follower)
    assert not db.unread(follower, now)
    db.remove(owner, item.id)
    assert not db.unread(owner, now) and not db.unread(reader, now)
    assert not db.db.execute("PRAGMA foreign_key_check").fetchall()


def test_reject_and_withdraw_change_preserves_card(db, publish, now, raw):
    item = publish()
    mod = db.actor(9)
    changed = {**raw, "title": "Новое название"}
    edit = db.submit(item.owner, changed, now, origin=item.id)
    db.moderate(mod, edit, now, "decline", REASONS[-1])
    assert db.shared(item.code, now) == item
    assert db.get(item.owner, edit, now).reason == REASONS[-1]
    edit2 = db.submit(item.owner, changed, now, origin=item.id)
    db.remove(item.owner, edit2)
    assert db.shared(item.code, now) == item and db.pending_edit(item.id) is None
    edit3 = db.submit(item.owner, changed, now, origin=item.id)
    db.moderate(mod, item.id, now, "hide", REASONS[-1])
    with pytest.raises(Problem):
        db.moderate(mod, edit3, now, "approve")
    assert not db.catalog(db.actor(3), "project", now)
    assert not db.catalog(mod, "pending", now)


def test_event_calendar_update_keeps_uid(db, publish, now, raw):
    event = publish(kind="event", when="01.01.2027 18:30")
    who = db.actor(2)
    db.participate(who, event.id, now, True)
    db.bookmark(who, event.id, now, True)
    first = event_file(event, now)
    edit = db.submit(
        event.owner, {**raw, "kind": "event", "when": "02.01.2027 18:30"}, now, origin=event.id
    )
    db.moderate(db.actor(9), edit, now, "approve")
    second = event_file(db.get(who, event.id, now), now)
    uid = f"UID:{event.code}@timdate.local"
    assert uid in first and uid in second
    assert "SEQUENCE:0" in first and "SEQUENCE:1" in second
    assert "DTSTART:20270102T153000Z" in second
    assert db.unread(who, now) == 1
    assert db.unread(who, now + timedelta(days=3)) == 0


def test_old_database_migration(campus, key, tmp_path, now, raw):
    target = tmp_path / "v2.sqlite"
    old = sqlite3.connect(target)
    old.executescript(SCHEMA + AWARD_SCHEMA)
    old.close()
    store = Store(target, key, frozenset({9}), campus)
    try:
        assert store.db.execute("PRAGMA user_version").fetchone()[0] == 3
        n = store.submit(store.actor(2), raw, now)
        store.moderate(store.actor(9), n, now, "approve")
        assert store.unread(store.actor(2), now) == 1
        assert store.db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        store.close()
