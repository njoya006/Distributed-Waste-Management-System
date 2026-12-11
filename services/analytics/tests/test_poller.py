import threading
from collections.abc import Iterator
from datetime import timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from app.poller import Poller
from app.readmodel import MemoryReadModel, PollState
from lab.locations_mock import ReportStore, create_mock
from tests.conftest import NOW

OVERLAP = timedelta(seconds=10)
LATER = NOW + timedelta(minutes=1)


@pytest.fixture
def store() -> ReportStore:
    reports = ReportStore(seed=7)
    reports.seed(30, NOW)
    return reports


@pytest.fixture
def mock(store: ReportStore) -> Iterator[TestClient]:
    with TestClient(create_mock(store)) as client:
        yield client


def _poller(model: MemoryReadModel, client: httpx.Client, token: str | None = "t") -> Poller:
    # Page size 7 forces several pages for 30 reports.
    return Poller(model, client, token, page_size=7, overlap=OVERLAP, now=lambda: LATER)


def _stored(model: MemoryReadModel) -> dict[str, int]:
    return {
        s.id: s.version
        for tenant in ("district-douala-01", "district-douala-02")
        for s in model.states_at(tenant, LATER)
    }


def test_first_poll_reads_every_page(store: ReportStore, mock: TestClient) -> None:
    model = MemoryReadModel()
    assert _poller(model, mock).poll_once() == 30
    expected = {r["id"]: r["version"] for r in store.list(None)}
    assert _stored(model) == expected


def test_state_moves_only_after_a_complete_poll(store: ReportStore, mock: TestClient) -> None:
    model = MemoryReadModel()
    _poller(model, mock).poll_once()
    # Watermark: newest change received minus the overlap; complete up to poll start minus it.
    assert model.poll_state() == PollState(watermark=NOW - OVERLAP, data_as_of=LATER - OVERLAP)


def test_next_poll_asks_only_for_changes_and_keeps_history(
    store: ReportStore, mock: TestClient
) -> None:
    model = MemoryReadModel()
    poller = _poller(model, mock)
    poller.poll_once()
    changed = store.list(None)[0]
    store.update(changed["id"], NOW + timedelta(seconds=30), amount_bucket="overflow")
    received = poller.poll_once()
    # Only versions newer than the watermark come back: the change plus overlap repeats.
    assert 1 <= received < 30
    assert _stored(model)[changed["id"]] == changed["version"] + 1
    # The earlier version is still there for as_of snapshots.
    before = model.states_at(changed["tenant_id"], NOW)
    assert {s.id: s.version for s in before}[changed["id"]] == changed["version"]
    assert model.poll_state().watermark == NOW + timedelta(seconds=30) - OVERLAP


def test_quiet_poll_keeps_the_watermark(store: ReportStore, mock: TestClient) -> None:
    model = MemoryReadModel()
    model.save([], PollState(watermark=NOW, data_as_of=NOW))
    assert _poller(model, mock).poll_once() == 0
    assert model.poll_state() == PollState(watermark=NOW, data_as_of=LATER - OVERLAP)


def test_failed_poll_changes_nothing(mock: TestClient) -> None:
    model = MemoryReadModel()
    with pytest.raises(httpx.HTTPStatusError):
        _poller(model, mock, token=None).poll_once()  # the mock wants a token
    assert model.poll_state() == PollState(None, None)
    assert _stored(model) == {}


class _OneRound(threading.Event):
    def wait(self, timeout: float | None = None) -> bool:
        self.set()
        return True


def test_run_logs_a_failure_and_carries_on(
    mock: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    model = MemoryReadModel()
    _poller(model, mock, token=None).run(0, _OneRound())
    assert "poll failed" in caplog.text
    assert model.poll_state() == PollState(None, None)
