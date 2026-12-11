from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app import aggregate, geohash
from app.aggregate import RangeTooLarge, TooManyCells
from app.readmodel import BBox
from tests.conftest import NOW, version

DOUALA = ZoneInfo("Africa/Douala")


def test_location_turns_unknown_only_after_7_days() -> None:
    assert (
        aggregate.location_bucket(version("a", updated=NOW - timedelta(days=7)), NOW) == "moderate"
    )
    stale = version("a", updated=NOW - timedelta(days=7, seconds=1))
    assert aggregate.location_bucket(stale, NOW) == "unknown"


def test_summary_counts_locations_and_reports() -> None:
    states = [
        version("a", bucket="overflow"),
        version("b", bucket="overflow"),
        version("c", bucket="low"),
        version("d", bucket="high", updated=NOW - timedelta(days=9)),  # stale
    ]
    reports = [version("a", bucket="high"), version("c", bucket="low")]
    body = aggregate.summary(states, reports, NOW)
    assert body["locations"] == {
        "total": 4,
        "by_bucket": {"empty": 0, "low": 1, "moderate": 0, "high": 0, "overflow": 2, "unknown": 1},
    }
    assert body["reports"]["total"] == 2
    assert body["reports"]["by_bucket"]["high"] == 1
    assert body["overflow_share"] == 0.5


def test_summary_without_locations_has_zero_overflow_share() -> None:
    assert aggregate.summary([], [], NOW)["overflow_share"] == 0


def test_invalid_records_and_other_waste_types_are_left_out() -> None:
    states = [
        version("a"),
        version("b", status="invalid"),
        version("c", waste="plastic"),
        version("d", status="collected"),
    ]
    assert {s.id for s in aggregate.live_states(states, {"household"})} == {"a", "d"}
    firsts = [version("a"), version("b"), version("c", waste="plastic")]
    assert {r.id for r in aggregate.counted_reports(firsts, states, set())} == {"a", "c"}


@pytest.mark.parametrize(
    ("interval", "first_start", "count"),
    [
        ("day", "2026-11-03T00:00:00+01:00", 8),  # 10 Nov 00:00 Douala is before `to`
        ("week", "2026-11-02T00:00:00+01:00", 2),  # Monday on or before 3 November
        ("month", "2026-11-01T00:00:00+01:00", 1),
    ],
)
def test_intervals_start_at_local_midnight(interval: str, first_start: str, count: int) -> None:
    start = datetime.fromisoformat("2026-11-03T05:00:00+00:00")
    end = datetime.fromisoformat("2026-11-10T00:00:00+00:00")
    starts = aggregate.interval_starts(start, end, interval, DOUALA, 400)  # type: ignore[arg-type]
    assert starts[0].isoformat() == first_start
    assert len(starts) == count


def test_more_intervals_than_allowed_is_rejected() -> None:
    start = datetime.fromisoformat("2026-01-01T00:00:00+01:00")
    assert (
        len(aggregate.interval_starts(start, start + timedelta(days=10), "day", DOUALA, 10)) == 10
    )
    with pytest.raises(RangeTooLarge):
        aggregate.interval_starts(start, start + timedelta(days=11), "day", DOUALA, 10)


def test_timeseries_puts_each_report_in_its_interval() -> None:
    start = datetime.fromisoformat("2026-11-01T00:00:00+01:00")
    starts = aggregate.interval_starts(start, start + timedelta(days=2), "day", DOUALA, 400)
    reports = [
        version("a", bucket="low", observed=start + timedelta(hours=3)),
        version("b", bucket="high", observed=start + timedelta(days=1, hours=23, minutes=59)),
        version("c", bucket="high", observed=start + timedelta(days=1)),
    ]
    points = aggregate.timeseries(reports, starts, "day")
    assert [p["start"] for p in points] == [
        "2026-11-01T00:00:00+01:00",
        "2026-11-02T00:00:00+01:00",
    ]
    assert [p["total"] for p in points] == [1, 2]
    assert points[1]["by_bucket"]["high"] == 2


def test_areas_group_locations_into_cells() -> None:
    states = [
        version("a", bucket="overflow", lat=4.0512, lon=9.7064),
        version("b", bucket="low", lat=4.0513, lon=9.7065),
        version("c", bucket="empty", lat=4.0900, lon=9.7500),
    ]
    features = aggregate.areas(states, NOW, 6, 5000, 4)
    by_id = {f["id"]: f for f in features}
    cell = by_id["s0wzhc"]
    assert cell["properties"]["locations"] == 2
    assert cell["geometry"]["coordinates"] == [9.706421, 4.051208]
    # One overflow and one low: a tie, so the fuller bucket wins.
    assert cell["properties"]["dominant_bucket"] == "overflow"
    assert len(features) == 2


def test_unknown_loses_a_tie() -> None:
    states = [
        version("a", bucket="empty"),
        version("b", bucket="high", updated=NOW - timedelta(days=30)),
    ]
    feature = aggregate.areas(states, NOW, 6, 5000, 4)[0]
    assert feature["properties"]["by_bucket"]["unknown"] == 1
    assert feature["properties"]["dominant_bucket"] == "empty"


def test_too_many_cells_suggests_a_precision_that_fits() -> None:
    states = [version(str(i), lat=4.0 + i * 0.01, lon=9.7) for i in range(6)]
    with pytest.raises(TooManyCells) as caught:
        aggregate.areas(states, NOW, 7, 3, 4)
    assert caught.value.cell_count == 6
    expected = next(
        p
        for p in (6, 5, 4)
        if len({geohash.encode(s.latitude, s.longitude, p) for s in states}) <= 3
    )
    assert caught.value.suggested_precision == expected


def test_extent_is_the_smallest_box_holding_every_location() -> None:
    states = [version("a", lat=4.0, lon=9.7), version("b", lat=4.1, lon=9.6)]
    assert aggregate.extent(states) == BBox(9.6, 4.0, 9.7, 4.1)
    assert aggregate.extent([]) is None
