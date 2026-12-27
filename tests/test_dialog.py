from datetime import timedelta

from timdate.engine import SESSION_SECONDS


def key(page, label):
    for row in page.rows:
        for button in row:
            if label in button.text:
                assert 1 <= len(button.action.encode()) <= 64
                return button.action
    raise AssertionError((label, page))


def flow(engine, now, uid, *steps):
    page = None
    for step in steps:
        if step.startswith(("/", "=")):
            page = engine.handle(uid, text=step.removeprefix("="), now=now)
        else:
            page = engine.handle(uid, callback=key(page, step), now=now)
        assert page.text and len(page.text) <= 4096
    return page


def test_project_to_review_to_ranking(engine, db, now):
    page = flow(
        engine,
        now,
        1,
        "/start",
        "Предложить",
        "Проект",
        "=Теплицы <и> сад",
        "Видеосъёмка",
        "С нуля",
        "Очно",
        "=Павильон",
        "Агробиотехнологии",
        "Все курсы",
        "Без привязки",
        "=Снимаем кино про растения. Рады всей команде.",
        "=Группа — Композиция",
        "Изменить",
        "Название",
        "=Проект <Кино> & творчество",
    )
    assert "&lt;Кино&gt; &amp;" in page.text and "Композиция" in page.text
    submit = key(page, "Отправить")
    assert "проверке" in engine.handle(1, callback=submit, now=now).text
    assert engine.handle(1, callback=submit, now=now).notice
    assert "Кино" not in flow(engine, now, 2, "/projects").text
    assert "только модераторам" in flow(engine, now, 2, "/admin").text
    mod_page = flow(engine, now, 9, "/moderation", "Заявки", "Кино")
    approve = key(mod_page, "Опубликовать")
    assert engine.handle(2, callback=approve, now=now).notice
    assert not db.catalog(db.actor(2), "project", now)
    assert "Опубликовано" in engine.handle(9, callback=approve, now=now).text
    page = flow(engine, now, 2, "/projects", "Кино", "Поддержать", "Сохранить", "Хочу участвовать")
    assert "Отметили участие · 1" in page.text
    assert "Поддержали за месяц · 1" in page.text
    assert key(flow(engine, now, 2, "/top"), "Кино")
    assert key(flow(engine, now, 2, "/mine", "Избранное"), "Кино")
    assert key(flow(engine, now, 2, "/mine", "Участвую"), "Кино")
    assert (
        "Участвую"
        not in flow(engine, now, 2, "/projects", "Кино", "отменить", "Убрать голос", "Убрать").text
    )
    assert not db.catalog(db.actor(2), "saved", now)


def test_fix_rejected_form(engine, db, raw, now):
    db.submit(db.actor(1), raw, now)
    page = flow(engine, now, 9, "/admin", "Заявки", "Сад", "Вернуть", "Неточность")
    assert "возвращена" in page.text
    page = flow(
        engine,
        now,
        1,
        "/mine",
        "публикации",
        "Сад",
        "Исправить",
        "Описание",
        "=Снимаем фильм для фестиваля. Сбор в фойе в пятницу.",
    )
    assert "предпросмотр" in page.text.lower()
    engine.handle(1, callback=key(page, "Отправить"), now=now)
    assert len(db.catalog(db.actor(9), "pending", now)) == 1
    flow(engine, now, 1, "/mine", "публикации", "Нужны правки", "Удалить", "Да, удалить")
    assert len(db.catalog(db.actor(1), "mine", now)) == 1


def test_event_form(engine, db, publish, now):
    org = publish(kind="squad", title="Агроотряд")
    page = flow(
        engine,
        now,
        2,
        "/new",
        "Событие",
        "=Открытый показ",
        "Театр",
        "Драйв",
        "Онлайн",
        "Все институты",
        "1 курс",
        "=некорректно",
        "=01.01.2027 18:30",
        "Агроотряд",
        "=Встречаемся в открытом зале для просмотра спектакля.",
        "Без музыки",
        "Изменить",
        "Формат",
        "Гибрид",
        "=Зал номер три",
        "Отправить",
    )
    assert "на проверке" in page.text
    result = db.catalog(db.actor(9), "pending", now)[0].card
    assert result.team == org.id and result.venue == "Зал номер три"
    assert result.kind == "event" and result.starts > now.timestamp()


def test_link_invitation_and_team(engine, db, publish, now):
    org = publish(kind="squad", title="Агроотряд")
    item = publish(team=str(org.id))
    page = flow(engine, now, 2, f"/start p_{item.code}", "Хочу участвовать", "Поделиться")
    assert item.code in page.text and "t.me/share" in page.rows[0][0].url
    assert db.stats(item.owner, item.id, now).referrals == 1
    assert "Сад" in flow(engine, now, 1, "/squads", "Агроотряд", "Проекты", "Сад").text
    assert "недоступна" in flow(engine, now, 3, "/start p_aaaaaaaaaaaaaaaa").text


def test_filters_pages_search(engine, publish, now):
    for i in range(7):
        publish(title=f"Фильм номер {i}")
    page = flow(engine, now, 2, "/projects", "Следующие")
    assert "Страница 2" in page.text
    page = flow(
        engine,
        now,
        2,
        "/projects",
        "Фильтры",
        "Институт",
        "Садоводство",
        "Курс",
        "2 курс",
        "Вайб",
        "С нуля",
        "Показать",
        "Поиск",
        "=ФИЛЬМ 4",
    )
    assert key(page, "Фильм номер 4")
    assert "Совпадений нет" in flow(engine, now, 2, "/projects", "Поиск", "=zzzz").text
    assert "Страница 1" in flow(engine, now, 2, "/projects", "Поиск", "=zzzz", "Сбросить").text


def test_privacy_and_stale_buttons(engine, publish, now):
    publish()
    button = key(flow(engine, now, 1, "/delete"), "Да, удалить")
    later = now + timedelta(seconds=SESSION_SECONDS)
    assert engine.handle(1, callback=button, now=later).notice
    assert key(flow(engine, later, 3, "/projects"), "Сад")
    flow(engine, later, 1, "/privacy", "Удалить мои данные", "Да, удалить")
    assert "первым" in flow(engine, later, 3, "/projects").text
    assert not engine.handle(4, now=later).prompt


def test_reports_and_removal(engine, publish, now):
    publish()
    flow(engine, now, 2, "/projects", "Сад", "Пожаловаться", "Спам")
    page = flow(engine, now, 9, "/admin", "Жалобы", "Сад")
    assert "Спам" in page.text
    flow(engine, now, 9, "/admin", "Жалобы", "Сад", "Снять", "Спам")
    assert "первым" in flow(engine, now, 2, "/projects").text
    assert "Спам" in flow(engine, now, 1, "/mine", "публикации", "Сад").text


def test_bad_input_and_cancel(engine, now):
    page = flow(engine, now, 1, "/new", "Студотряд", "=t.me/bad")
    assert "Убери" in page.text
    assert "Файл" in engine.handle(1, now=now).text
    assert "Тимирязевка" in flow(engine, now, 1, "/cancel").text
    assert "Твой Telegram ID" in flow(engine, now, 1, "/id").text
    assert "Как устроен" in flow(engine, now, 1, "/unknown").text


def test_award_confirmation_and_visibility(engine, db, now, publish):
    item = publish()
    db.vote(db.actor(3), item.id, now, True)
    later = now + timedelta(days=1)
    page = flow(engine, later, 9, "/admin", "Итоги месяца", "Отметить вручение")
    assert "Сад в кадре" in page.text and "покупка" in page.text
    confirm = key(page, "Подтверждаю")
    assert engine.handle(4, callback=confirm, now=later).notice
    assert "Premium вручён" in engine.handle(9, callback=confirm, now=later).text
    assert "Premium вручён" in flow(engine, later, 2, "/top", "Прошлый месяц").text
    db.erase(item.owner)
    page = flow(engine, later, 2, "/top", "Прошлый месяц")
    assert item.card.title not in page.text


def test_calendar_export(engine, now, publish):
    item = publish(
        kind="event",
        when="01.01.2027 00:01",
        title="Мастерская, театр и музыка",
        venue="Аллея, павильон 1",
        body="Готовим декорации. " * 20,
    )
    page = flow(engine, now, 1, "/events", "Мастерская", "в календарь")
    ics = page.calendar
    assert ics.startswith("BEGIN:VCALENDAR\r\n") and ics.endswith("END:VCALENDAR\r\n")
    assert all(len(line.encode()) <= 75 for line in ics.split("\r\n"))
    assert "DTSTART:20261231T210100Z" in ics
    assert "LOCATION:Аллея\\, павильон 1" in ics
    assert item.card.body in ics.replace("\r\n ", "")
    assert not engine.handle(1, text="лишний текст", now=now).calendar


def test_full_edit_flow_and_updates(engine, db, publish, now):
    item = publish()
    flow(engine, now, 2, "/projects", "Сад", "Сохранить")
    page = flow(
        engine,
        now,
        1,
        "/updates",
        "Сад",
        "Редактировать",
        "Площадка",
        "=Зелёный кинозал",
        "Отправить правки",
    )
    assert "Правки на проверке" in page.text
    before = flow(engine, now, 2, "/projects", "Сад")
    assert "Зелёный кинозал" not in before.text
    pending = flow(engine, now, 9, "/moderation", "Заявки", "Правки")
    assert "До правок" in pending.text and "Клуб кинолюбителей" in pending.text
    assert "Зелёный кинозал" in pending.text
    engine.handle(9, callback=key(pending, "Принять правки"), now=now)
    assert db.pending_edit(item.id) is None
    assert key(flow(engine, now, 2, "/start"), "Мой раздел · 1")
    assert "Зелёный кинозал" in flow(engine, now, 2, "/mine", "Обновления", "Сад").text
    assert "всё прочитал" in flow(engine, now, 2, "/updates").text


def test_author_can_correct_declined_revision(engine, db, now, publish):
    item = publish()
    flow(
        engine,
        now,
        1,
        "/mine",
        "Мои публикации",
        "Сад",
        "Редактировать",
        "Площадка",
        "=Лекторий",
        "Отправить правки",
    )
    flow(engine, now, 9, "/admin", "Заявки", "Правки", "Вернуть", "Неточность")
    flow(
        engine,
        now,
        1,
        "/updates",
        "Нужны правки",
        "Исправить",
        "Площадка",
        "=Лекторий в клубе",
        "Отправить правки",
    )
    flow(engine, now, 9, "/admin", "Заявки", "Правки", "Принять правки")
    assert db.shared(item.code, now).card.venue == "Лекторий в клубе"
    assert len(db.catalog(item.owner, "mine", now)) == 1


def test_old_event_button_cannot_join_after_reschedule(engine, db, now, publish, raw):
    event = publish(kind="event", when="01.01.2027 18:30")
    old = flow(engine, now, 2, "/events", "Сад")
    proposal = {**raw, "kind": "event", "when": "02.01.2027 19:45"}
    edit = db.submit(event.owner, proposal, now, origin=event.id)
    db.moderate(db.actor(9), edit, now, "approve")
    fresh = engine.handle(2, callback=key(old, "Я иду"), now=now)
    assert "Карточка изменилась" in fresh.text and "19:45" in fresh.text
    assert not db.stats(db.actor(2), event.id, now).joined
    engine.handle(2, callback=key(fresh, "Я иду"), now=now)
    assert db.stats(db.actor(2), event.id, now).joined


def test_do_not_repeat_removed_card_on_plain_text(engine, db, now, publish):
    item = publish()
    flow(engine, now, 2, "/projects", "Сад")
    db.erase(item.owner)
    assert item.card.title not in engine.handle(2, text="?", now=now).text


def test_next_in_queue_reads_current_state(engine, db, now, raw):
    a, b, c = [
        db.submit(db.actor(uid), {**raw, "title": title}, now)
        for uid, title in enumerate(["Сад", "Фильм", "Сцена"], 1)
    ]
    page = flow(engine, now, 9, "/moderation", "Заявки", "Сад", "Опубликовать")
    db.moderate(db.actor(10), b, now, "approve")
    next_page = engine.handle(9, callback=key(page, "Следующая заявка"), now=now)
    assert "Сцена" in next_page.text
    assert db.catalog(db.actor(9), "pending", now)[0].id == c
    assert db.get(db.actor(5), a, now).status == "active"
