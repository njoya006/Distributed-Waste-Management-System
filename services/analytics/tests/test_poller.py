import threading
from collections.abc import Iterator
from datetime import timedelta
from typing import get_args

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import String

from app.aggregate import BUCKETS
from app.poller import AmountBucket, PolledReport, Poller, PollResult
from app.readmodel import MemoryReadModel, PollState
from app.tables import report_versions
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
    assert _poller(model, mock).poll_once() == PollResult(stored=30, skipped=0)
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
    received = poller.poll_once().stored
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
    assert _poller(model, mock).poll_once() == PollResult(stored=0, skipped=0)
    assert model.poll_state() == PollState(watermark=NOW, data_as_of=LATER - OVERLAP)


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"amount_bucket": "full"}, "amount_bucket"),  # a bucket outside the palette
        ({"latitude": 123.4}, "latitude"),
        ({"tenant_id": None}, "tenant_id"),
        ({"observed_at": "2026-12-01T10:00:00"}, "observed_at"),  # no offset
        ({"waste_type": "construction-and-demolition"}, "waste_type"),  # longer than the column
    ],
)
def test_a_bad_item_is_skipped_and_the_poll_goes_on(
    store: ReportStore,
    mock: TestClient,
    caplog: pytest.LogCaptureFixture,
    changes: dict[str, object],
    field: str,
) -> None:
    bad = store.list(None)[12]  # page 2 of 5
    store.update(bad["id"], NOW + timedelta(seconds=30), **changes)
    model = MemoryReadModel()
    assert _poller(model, mock).poll_once() == PollResult(stored=29, skipped=1)
    assert bad["id"] not in _stored(model)
    # The watermark still moves, so the next poll is not stuck on the same page.
    assert model.poll_state() == PollState(watermark=NOW - OVERLAP, data_as_of=LATER - OVERLAP)
    assert f"id={bad['id']!r} version={bad['version'] + 1}" in caplog.text
    assert f"invalid fields: {field}" in caplog.text
    # Values are not logged, only which fields failed.
    assert "123.4" not in caplog.text and "'full'" not in caplog.text


def test_a_later_good_version_of_a_skipped_item_is_read(
    store: ReportStore, mock: TestClient
) -> None:
    bad = store.list(None)[0]
    store.update(bad["id"], NOW + timedelta(seconds=30), amount_bucket="full")
    model = MemoryReadModel()
    poller = _poller(model, mock)
    poller.poll_once()
    assert bad["id"] not in _stored(model)
    # Feature 18 fixes the record: the new version replaces the bad one in /reports.
    store.update(bad["id"], NOW + timedelta(seconds=40), amount_bucket="high")
    assert poller.poll_once().skipped == 0
    assert _stored(model)[bad["id"]] == bad["version"] + 2


def test_a_non_object_item_is_skipped(caplog: pytest.LogCaptureFixture) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"items": ["oops", None], "next_cursor": None})

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://locations")
    assert _poller(MemoryReadModel(), client).poll_once() == PollResult(stored=0, skipped=2)
    assert "id=None version=None" in caplog.text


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


def test_a_401_says_the_token_is_missing_or_expired(
    mock: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    _poller(MemoryReadModel(), mock, token=None).run(0, _OneRound())
    assert "LOCATIONS_TOKEN is missing or expired" in caplog.text
    assert "#250" in caplog.text


def test_a_successful_round_logs_the_skipped_count(
    store: ReportStore, mock: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO")
    store.update(store.list(None)[0]["id"], NOW, amount_bucket="full")
    _poller(MemoryReadModel(), mock).run(0, _OneRound())
    assert "poll complete: 29 report versions, 1 skipped" in caplog.text


def test_amount_buckets_match_the_aggregation() -> None:
    assert get_args(AmountBucket) == BUCKETS


def test_text_limits_match_the_table_columns() -> None:
    # A value the table cannot hold must be skipped here, not fail the save of a poll.
    for name, field in PolledReport.model_fields.items():
        column = report_versions.c[name]
        if not isinstance(column.type, String):
            continue
        assert column.type.length is not None, name
        if name == "amount_bucket":  # bounded by its values
            assert max(map(len, BUCKETS)) <= column.type.length
            continue
        limits = [m.max_length for m in field.metadata if hasattr(m, "max_length")]
        assert limits == [column.type.length], name
