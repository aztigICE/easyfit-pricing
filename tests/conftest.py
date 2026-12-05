from datetime import date, timedelta

import pytest

import storage


class Clock:
    """Mutable "today" for tests."""

    def __init__(self, today: date):
        self.today = today

    def __call__(self) -> date:
        return self.today

    def advance(self, days: int) -> None:
        self.today += timedelta(days=days)


MON = date(2026, 11, 2)  # a Monday


@pytest.fixture
def clock():
    return Clock(MON)


@pytest.fixture
def store(tmp_path, clock):
    s = storage.Storage(tmp_path / "easyfit.db", today_fn=clock)
    yield s
    s.close()
