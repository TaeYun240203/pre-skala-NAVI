import asyncio
import logging
import threading

import pytest
from fastapi.testclient import TestClient

from service.mail_watch import MailWatch
from service.main import create_app


@pytest.mark.parametrize("seconds,token", [("0", "internal-test"), ("60", "")])
def test_disabled_poller_creates_no_task(monkeypatch, tmp_path, caplog, seconds, token):
    monkeypatch.setattr("service.settings.ROOT", tmp_path)
    monkeypatch.setenv("DATABASE_URL", "sqlite:///" + str(tmp_path / "mail.db"))
    monkeypatch.setenv("MAIL_POLL_SECONDS", seconds)
    monkeypatch.setenv("INTERNAL_TOKEN", token)
    started = []

    async def run(self, stop):
        started.append(self)

    monkeypatch.setattr(MailWatch, "run", run)
    caplog.set_level(logging.WARNING, logger="service.main")

    with TestClient(create_app()) as client:
        assert client.get("/health").status_code == 200

    assert started == []
    warnings = [record for record in caplog.records if record.name == "service.main"]
    assert len(warnings) == (0 if token else 1)


def test_enabled_poller_runs_off_loop_and_shutdown_joins_cycle(monkeypatch, tmp_path):
    monkeypatch.setattr("service.settings.ROOT", tmp_path)
    monkeypatch.setenv("DATABASE_URL", "sqlite:///" + str(tmp_path / "mail.db"))
    monkeypatch.setenv("MAIL_POLL_SECONDS", "60")
    monkeypatch.setenv("INTERNAL_TOKEN", "internal-test")
    entered = threading.Event()
    release = threading.Event()
    completed = threading.Event()
    cycles = []
    original_cycle = MailWatch.cycle

    def cycle(self):
        with pytest.raises(RuntimeError):
            asyncio.get_running_loop()
        cycles.append(self)
        entered.set()
        assert release.wait(timeout=5)
        original_cycle(self)
        completed.set()

    monkeypatch.setattr(MailWatch, "cycle", cycle)

    with TestClient(create_app()) as client:
        try:
            assert entered.wait(timeout=5)
            assert client.get("/health").status_code == 200
        finally:
            release.set()

    assert completed.is_set()
    assert len(cycles) == 1


def test_run_survives_cycle_error_and_processes_next_cycle(monkeypatch, caplog):
    caplog.set_level(logging.WARNING, logger="service.mail_watch")
    calls = []

    async def exercise():
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        watch = MailWatch(None, None, {"MAIL_POLL_SECONDS": "0"})

        def cycle():
            calls.append(len(calls) + 1)
            if len(calls) == 1:
                raise RuntimeError("private cycle details")
            loop.call_soon_threadsafe(stop.set)

        monkeypatch.setattr(watch, "cycle", cycle)
        await asyncio.wait_for(watch.run(stop), timeout=5)

    asyncio.run(exercise())

    assert calls == [1, 2]
    warnings = [record for record in caplog.records if record.name == "service.mail_watch"]
    assert [record.args for record in warnings] == [("RuntimeError",)]
    assert all(record.exc_info is None for record in warnings)
    assert "private cycle details" not in caplog.text
