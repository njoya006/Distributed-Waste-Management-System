from datetime import timedelta
from typing import Any

import httpx
import pytest

from app import volume
from app.main import create_app
from app.readmodel import MemoryReadModel, PollState
from lab.tokens import TokenSigner
from tests.conftest import NOW, Check, version

BASE = "/api/v1/analytics/volume"
PERIOD = {"from": "2026-11-29T00:00:00Z", "to": "2026-12-06T12:00:00Z"}
DAY = timedelta(days=1)


@pytest.fixture
def seeded(read_model: MemoryReadModel) -> MemoryReadModel:
    read_model.save(
        [
            # a: reported "low", re-estimated as "overflow" a day later.
            version("a", 1, bucket="low", observed=NOW - 2 * DAY),
            version("a", 2, bucket="overflow", observed=NOW - 2 * DAY, updated=NOW - DAY),
            version("b", 1, bucket="high", observed=NOW - 3 * DAY, lat=4.06, lon=9.72),
            # c: marked invalid, so it is left out everywhere.
            version("c", 1, bucket="overflow", observed=NOW - 2 * DAY),
            version("c", 2, status="invalid", observed=NOW - 2 * DAY, updated=NOW - DAY),
            # d: another district.
            version("d", 1, bucket="empty", tenant="district-douala-02"),
            # e: unchanged for 10 days, so its bucket is "unknown"; observed before `from`.
            version("e", 1, observed=NOW - 10 * DAY, lat=4.07, lon=9.69),
        ],
        PollState(watermark=NOW, data_as_of=NOW),
    )
    return read_model


def _auth(signer: TokenSigner, role: str = "supervisor") -> dict[str, str]:
    return {"Authorization": f"Bearer {signer.token(role, 'district-douala-01')}"}


async def _get(
    api: httpx.AsyncClient, signer: TokenSigner, path: str, role: str = "supervisor", **params: Any
) -> httpx.Response:
    return await api.get(f"{BASE}/{path}", params={**PERIOD, **params}, headers=_auth(signer, role))


@pytest.mark.anyio
async def test_summary_counts_locations_and_reports(
    api: httpx.AsyncClient, signer: TokenSigner, seeded: MemoryReadModel, contract_schema: Check
) -> None:
    response = await _get(api, signer, "summary")
    assert response.status_code == 200
    body = response.json()
    contract_schema("VolumeSummary", body)
    assert body["tenant_id"] == "district-douala-01"
    assert body["data_as_of"] == "2026-12-06T12:00:00Z"
    assert body["locations"]["total"] == 3
    assert body["locations"]["by_bucket"] == {
        "empty": 0,
        "low": 0,
        "moderate": 0,
        "high": 1,
        "overflow": 1,
        "unknown": 1,
    }
    # Each report counts once, with the bucket it was first reported with.
    assert body["reports"] == {
        "total": 2,
        "by_bucket": {"empty": 0, "low": 1, "moderate": 0, "high": 1, "overflow": 0},
    }
    assert body["overflow_share"] == 0.333
    assert response.headers["Cache-Control"] == "private, max-age=60"
    # Answers depend on the token, so a cache may reuse one only for the same token.
    assert response.headers["Vary"] == "Authorization"


@pytest.mark.anyio
async def test_waste_type_filter_accepts_a_list(
    api: httpx.AsyncClient, signer: TokenSigner, seeded: MemoryReadModel
) -> None:
    response = await _get(api, signer, "summary", waste_type="plastic,organic")
    assert response.json()["locations"]["total"] == 0
    response = await _get(api, signer, "summary", waste_type=["plastic", "household"])
    assert response.json()["locations"]["total"] == 3


@pytest.mark.anyio
async def test_as_of_returns_the_snapshot_at_that_instant(
    api: httpx.AsyncClient, signer: TokenSigner, seeded: MemoryReadModel
) -> None:
    body = (await _get(api, signer, "summary", as_of="2026-12-05T00:00:00Z")).json()
    assert body["data_as_of"] == "2026-12-05T00:00:00Z"
    # Before the re-estimate, a was still "low"; c was not yet invalid.
    by_bucket = body["locations"]["by_bucket"]
    assert (by_bucket["low"], by_bucket["overflow"], by_bucket["high"]) == (1, 1, 1)


@pytest.mark.anyio
async def test_as_of_after_the_last_poll_is_refused(
    api: httpx.AsyncClient, signer: TokenSigner, seeded: MemoryReadModel, contract_schema: Check
) -> None:
    response = await _get(api, signer, "summary", as_of="2026-12-06T13:00:00Z")
    assert response.status_code == 400
    contract_schema("ErrorEnvelope", response.json())
    error = response.json()["error"]
    assert error["code"] == "AS_OF_NOT_AVAILABLE"
    assert error["details"] == {"data_as_of": "2026-12-06T12:00:00Z"}


@pytest.mark.anyio
async def test_timeseries_puts_each_report_in_its_day(
    api: httpx.AsyncClient, signer: TokenSigner, seeded: MemoryReadModel, contract_schema: Check
) -> None:
    response = await _get(
        api,
        signer,
        "timeseries",
        interval="day",
        tz="UTC",
        **{"from": "2026-12-01T00:00:00Z", "to": "2026-12-06T00:00:00Z"},
    )
    assert response.status_code == 200
    body = response.json()
    contract_schema("VolumeTimeseries", body)
    assert [p["start"] for p in body["points"]][:2] == [
        "2026-12-01T00:00:00+00:00",
        "2026-12-02T00:00:00+00:00",
    ]
    assert [p["total"] for p in body["points"]] == [0, 0, 1, 1, 0]
    assert body["points"][2]["by_bucket"]["high"] == 1  # b, 3 Dec
    assert body["points"][3]["by_bucket"]["low"] == 1  # a, 4 Dec


@pytest.mark.anyio
async def test_timeseries_uses_douala_midnight_by_default(
    api: httpx.AsyncClient, signer: TokenSigner, seeded: MemoryReadModel
) -> None:
    body = (await _get(api, signer, "timeseries", interval="week")).json()
    assert body["tz"] == "Africa/Douala"
    assert body["points"][0]["start"] == "2026-11-23T00:00:00+01:00"  # a Monday


@pytest.mark.anyio
async def test_areas_is_geojson_by_geohash_cell(
    api: httpx.AsyncClient, signer: TokenSigner, seeded: MemoryReadModel, contract_schema: Check
) -> None:
    response = await _get(api, signer, "areas")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/geo+json")
    body = response.json()
    contract_schema("AreaCollection", body)
    assert len(body["features"]) == 3
    assert {f["properties"]["dominant_bucket"] for f in body["features"]} == {
        "overflow",
        "high",
        "unknown",
    }


@pytest.mark.anyio
async def test_areas_bbox_limits_the_cells(
    api: httpx.AsyncClient, signer: TokenSigner, seeded: MemoryReadModel
) -> None:
    body = (await _get(api, signer, "areas", bbox="9.70,4.05,9.71,4.06")).json()
    assert [f["properties"]["locations"] for f in body["features"]] == [1]


@pytest.mark.anyio
async def test_too_many_cells_suggests_a_coarser_precision(
    api: httpx.AsyncClient,
    signer: TokenSigner,
    seeded: MemoryReadModel,
    monkeypatch: pytest.MonkeyPatch,
    contract_schema: Check,
) -> None:
    monkeypatch.setattr(volume, "MAX_CELLS", 1)
    response = await _get(api, signer, "areas", precision=6)
    assert response.status_code == 400
    contract_schema("ErrorEnvelope", response.json())
    error = response.json()["error"]
    assert error["code"] == "TOO_MANY_CELLS"
    assert error["details"] == {"cell_count": 3, "max_cells": 1, "suggested_precision": 4}


@pytest.mark.anyio
async def test_supervisor_cannot_read_another_district(
    api: httpx.AsyncClient, signer: TokenSigner, seeded: MemoryReadModel
) -> None:
    response = await _get(api, signer, "summary", tenant_id="district-douala-02")
    assert response.status_code == 403
    admin = await _get(api, signer, "summary", role="admin", tenant_id="district-douala-02")
    assert admin.status_code == 200
    assert admin.json()["locations"]["by_bucket"]["empty"] == 1


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("params", "code"),
    [
        ({"from": "2026-11-29T00:00:00"}, "VALIDATION_ERROR"),  # no offset
        ({"to": "2026-11-28T00:00:00Z"}, "VALIDATION_ERROR"),  # to before from
        ({"from": "2025-11-01T00:00:00Z"}, "RANGE_TOO_LARGE"),
        ({"from": "not-a-date"}, "VALIDATION_ERROR"),
        ({"waste_type": "food"}, "VALIDATION_ERROR"),
        ({"as_of": "2026-12-01T00:00:00"}, "VALIDATION_ERROR"),
    ],
)
async def test_bad_parameters_are_400(
    api: httpx.AsyncClient,
    signer: TokenSigner,
    seeded: MemoryReadModel,
    contract_schema: Check,
    params: dict[str, str],
    code: str,
) -> None:
    response = await _get(api, signer, "summary", **params)
    assert response.status_code == 400
    contract_schema("ErrorEnvelope", response.json())
    assert response.json()["error"]["code"] == code


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("path", "params"),
    [
        ("areas", {"bbox": "9.7,4.0,9.6"}),
        ("areas", {"bbox": "9.8,4.0,9.6,4.1"}),  # min > max
        ("areas", {"precision": "9"}),
        ("timeseries", {"tz": "Mars/Olympus"}),
        ("timeseries", {"interval": "hour"}),
    ],
)
async def test_bad_endpoint_options_are_400(
    api: httpx.AsyncClient,
    signer: TokenSigner,
    seeded: MemoryReadModel,
    path: str,
    params: dict[str, str],
) -> None:
    response = await _get(api, signer, path, **params)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


@pytest.mark.anyio
async def test_before_the_first_poll_the_api_says_not_ready(
    auth_key: None, signer: TokenSigner, contract_schema: Check
) -> None:
    transport = httpx.ASGITransport(app=create_app(read_model=MemoryReadModel()))
    async with httpx.AsyncClient(transport=transport, base_url="http://analytics") as api:
        response = await _get(api, signer, "summary")
    assert response.status_code == 503
    contract_schema("ErrorEnvelope", response.json())
    assert response.json()["error"]["code"] == "READ_MODEL_NOT_READY"


@pytest.mark.anyio
async def test_answer_stops_at_data_as_of_so_it_can_be_replayed(
    api: httpx.AsyncClient, signer: TokenSigner, seeded: MemoryReadModel
) -> None:
    # Polled already, but newer than the instant the read model is complete up to.
    late = version("b", 2, bucket="empty", observed=NOW - 3 * DAY, updated=NOW + DAY)
    seeded.save([late], PollState(watermark=NOW, data_as_of=NOW))
    to_tomorrow = {"to": "2026-12-07T12:00:00Z"}
    live = (await _get(api, signer, "summary", **to_tomorrow)).json()
    assert live["locations"]["by_bucket"]["high"] == 1  # b's later "empty" is not used yet
    replay = await _get(api, signer, "summary", as_of=live["data_as_of"], **to_tomorrow)
    assert replay.json() == live
