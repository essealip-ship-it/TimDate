import json
import sys
import threading
from http.client import HTTPConnection

import pytest
from telegram.error import InvalidToken, NetworkError

from timdate import __main__ as cli
from timdate.config import DEFAULT_BOT, ConfigError, Settings
from timdate.demo import Demo, PreviewServer


@pytest.fixture
def settings(tmp_path, key, now):
    return Settings(
        "12345:" + "t" * 35, key, frozenset(), DEFAULT_BOT, tmp_path / "db.sqlite", now.tzinfo
    )


def test_cli_dummy_run(settings, monkeypatch, capsys):
    trace = []

    class Loop:
        def run_polling(self, **kwargs):
            trace.append(kwargs)

    def fake_build(token, engine):
        assert token == settings.token and engine.username == DEFAULT_BOT
        return Loop()

    monkeypatch.setattr(cli.Settings, "load", lambda: settings)
    monkeypatch.setattr(cli, "build", fake_build)
    monkeypatch.setattr(sys, "argv", ["timdate", "run"])
    assert cli.main() == 0
    assert settings.database.exists()
    assert trace[0]["drop_pending_updates"] is False
    assert trace[0]["allowed_updates"] == ["message", "callback_query"]
    assert settings.token not in capsys.readouterr().out


@pytest.mark.parametrize("failure", [InvalidToken, NetworkError, OSError])
def test_cli_errors_do_not_print_token(settings, monkeypatch, capsys, failure):
    async def fail(*args):
        raise failure(settings.token)

    monkeypatch.setattr(cli.Settings, "load", lambda: settings)
    monkeypatch.setattr(cli, "inspect_bot", fail)
    monkeypatch.setattr(sys, "argv", ["timdate", "check"])
    assert cli.main() == 1
    assert settings.token not in capsys.readouterr().err


def test_cli_demo_without_env(monkeypatch, campus):
    called = []
    monkeypatch.setattr(sys, "argv", ["timdate", "demo", "--open", "--port", "0"])
    monkeypatch.setattr("timdate.demo.serve", lambda *args: called.append(args))
    monkeypatch.setattr(cli.Settings, "load", lambda: pytest.fail("Демо читает секреты"))
    assert cli.main() == 0
    assert called == [(campus, 0, True)]


def test_cli_invalid_config(monkeypatch, capsys):
    def fail():
        raise ConfigError("Нет .env")

    monkeypatch.setattr(cli.Settings, "load", fail)
    monkeypatch.setattr(sys, "argv", ["timdate", "run"])
    assert cli.main() == 1 and "Нет .env" in capsys.readouterr().err


def test_demo_offline_sharing_and_input(campus):
    demo = Demo(campus)
    try:
        page = demo.chat({"role": "student", "text": "/projects"})
        for key in ["Теплица в кадре", "Поделиться"]:
            btn = next(b for row in page["rows"] for b in row if key in b["text"])
            page = demo.chat({"role": "student", "callback": btn["action"]})
        assert "https://t.me" not in str(page) and "Демо" in page["text"]
        for invalid in [
            {"role": "root", "text": "/admin"},
            {"role": []},
            {"role": "moderator", "callback": 42},
            {"role": "student", "text": "t", "callback": "u"},
            {"role": "student", "text": "x" * 4097},
        ]:
            with pytest.raises(ValueError):
                demo.chat(invalid)
    finally:
        demo.engine.store.close()


def test_http_demo_loopback(campus):
    with PreviewServer(campus, 0) as server:
        # Keep SQLite on the creating thread, use a client thread for HTTP requests.
        results = []

        def fetch(method, path, data=None, origin=None, host=None):
            client = HTTPConnection("127.0.0.1", server.server_port, timeout=4)
            try:
                client.request(
                    method,
                    path,
                    body=json.dumps(data).encode() if data else None,
                    headers={
                        "Origin": origin or f"http://{server.address}",
                        "Host": host or server.address,
                        "Content-Type": "application/json",
                    },
                )
                res = client.getresponse()
                results.append((res.status, res.read(), res.headers))
            finally:
                client.close()

        def request(*args, **kwargs):
            worker = threading.Thread(target=fetch, args=args, kwargs=kwargs)
            worker.start()
            server.timeout = 4
            server.handle_request()
            worker.join(timeout=5)
            assert not worker.is_alive()
            return results[-1]

        status, body, headers = request("GET", "/")
        assert status == 200 and "TimDate" in body.decode() and "Content-Security-Policy" in headers
        assert request("GET", "/.env")[0] == 404
        assert request("GET", "/", host="example.com")[0] == 404
        assert request("GET", "/avatar.jpg")[1].startswith(b"\xff\xd8")
        assert request("POST", "/chat", {"text": "x"}, origin="https://example.com")[0] == 403
        assert request("POST", "/chat", {"role": "invalid"})[0] == 400
        assert request("POST", "/chat", ["bad"])[0] == 400
        payload = {"role": "moderator", "text": "/admin", "reset": True}
        status, body, headers = request("POST", "/chat", payload)
        assert status == 200 and "Модерация" in json.loads(body)["text"]
        assert "no-store" in headers["Cache-Control"]
