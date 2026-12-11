import bisect
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo

from app import geohash
from app.readmodel import BBox, ReportVersion

BUCKETS = ("empty", "low", "moderate", "high", "overflow")
LOCATION_BUCKETS = (*BUCKETS, "unknown")
# Palette "Unknown / stale": no change for more than 7 days.
STALE_AFTER = timedelta(days=7)
# Tie-break for dominant_bucket: the fuller bucket wins; unknown loses every tie.
_FULLNESS = {"unknown": -1, "empty": 0, "low": 1, "moderate": 2, "high": 3, "overflow": 4}

Interval = Literal["day", "week", "month"]


class RangeTooLarge(Exception):
    pass


@dataclass(frozen=True)
class TooManyCells(Exception):
    cell_count: int
    max_cells: int
    suggested_precision: int | None


def location_bucket(state: ReportVersion, end: datetime) -> str:
    return "unknown" if end - state.updated_at > STALE_AFTER else state.amount_bucket


def live_states(states: Iterable[ReportVersion], waste_types: set[str]) -> list[ReportVersion]:
    return [
        s
        for s in states
        if s.status != "invalid" and (not waste_types or s.waste_type in waste_types)
    ]


def counted_reports(
    firsts: Iterable[ReportVersion], states: Iterable[ReportVersion], waste_types: set[str]
) -> list[ReportVersion]:
    invalid = {s.id for s in states if s.status == "invalid"}
    return [
        f
        for f in firsts
        if f.id not in invalid and (not waste_types or f.waste_type in waste_types)
    ]


def _counts(buckets: Iterable[str], names: tuple[str, ...]) -> dict[str, int]:
    counter = Counter(buckets)
    return {name: counter.get(name, 0) for name in names}


def summary(
    states: list[ReportVersion], reports: list[ReportVersion], end: datetime
) -> dict[str, Any]:
    by_location = _counts((location_bucket(s, end) for s in states), LOCATION_BUCKETS)
    total = len(states)
    return {
        "locations": {"total": total, "by_bucket": by_location},
        "reports": {
            "total": len(reports),
            "by_bucket": _counts((r.amount_bucket for r in reports), BUCKETS),
        },
        "overflow_share": round(by_location["overflow"] / total, 3) if total else 0,
    }


def _add(start: datetime, interval: Interval) -> datetime:
    naive = start.replace(tzinfo=None)
    if interval == "day":
        naive += timedelta(days=1)
    elif interval == "week":
        naive += timedelta(days=7)
    else:
        year, month = (naive.year + 1, 1) if naive.month == 12 else (naive.year, naive.month + 1)
        naive = naive.replace(year=year, month=month)
    # Step in wall-clock time, so a daylight-saving change still starts at midnight.
    return naive.replace(tzinfo=start.tzinfo)


def interval_starts(
    start: datetime, end: datetime, interval: Interval, tz: ZoneInfo, max_points: int
) -> list[datetime]:
    local = start.astimezone(tz).replace(hour=0, minute=0, second=0, microsecond=0)
    if interval == "week":
        local -= timedelta(days=local.weekday())  # weeks start on Monday
    elif interval == "month":
        local = local.replace(day=1)
    starts: list[datetime] = []
    while local < end:
        starts.append(local)
        if len(starts) > max_points:
            raise RangeTooLarge
        local = _add(local, interval)
    return starts


def timeseries(
    reports: list[ReportVersion], starts: list[datetime], interval: Interval
) -> list[dict[str, Any]]:
    if not starts:
        return []
    end = _add(starts[-1], interval)
    per_interval: list[list[str]] = [[] for _ in starts]
    for r in reports:
        i = bisect.bisect_right(starts, r.observed_at) - 1
        if i >= 0 and r.observed_at < end:
            per_interval[i].append(r.amount_bucket)
    return [
        {
            "start": begin.isoformat(),
            "total": len(buckets),
            "by_bucket": _counts(buckets, BUCKETS),
        }
        for begin, buckets in zip(starts, per_interval, strict=True)
    ]


def extent(states: Iterable[ReportVersion]) -> BBox | None:
    points = [(s.longitude, s.latitude) for s in states]
    if not points:
        return None
    lons, lats = zip(*points, strict=True)
    return BBox(min(lons), min(lats), max(lons), max(lats))


def _cells(states: list[ReportVersion], precision: int) -> dict[str, list[ReportVersion]]:
    cells: dict[str, list[ReportVersion]] = {}
    for s in states:
        cells.setdefault(geohash.encode(s.latitude, s.longitude, precision), []).append(s)
    return cells


def areas(
    states: list[ReportVersion], end: datetime, precision: int, max_cells: int, min_precision: int
) -> list[dict[str, Any]]:
    cells = _cells(states, precision)
    if len(cells) > max_cells:
        suggested = next(
            (
                p
                for p in range(precision - 1, min_precision - 1, -1)
                if len(_cells(states, p)) <= max_cells
            ),
            None,
        )
        raise TooManyCells(len(cells), max_cells, suggested)
    features = []
    for code in sorted(cells):
        by_bucket = _counts((location_bucket(s, end) for s in cells[code]), LOCATION_BUCKETS)
        dominant = max(by_bucket, key=lambda b: (by_bucket[b], _FULLNESS[b]))
        lon, lat = geohash.centre(code)
        features.append(
            {
                "type": "Feature",
                "id": code,
                "geometry": {"type": "Point", "coordinates": [round(lon, 6), round(lat, 6)]},
                "properties": {
                    "geohash": code,
                    "locations": len(cells[code]),
                    "by_bucket": by_bucket,
                    "dominant_bucket": dominant,
                },
            }
        )
    return features
