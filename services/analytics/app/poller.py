import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import httpx
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError

from app.readmodel import PollState, ReadModel, ReportVersion

log = logging.getLogger(__name__)

# The palette's waste-amount buckets (app.aggregate.BUCKETS). A value outside them would
# be left out of every by_bucket count while still counted in the totals.
AmountBucket = Literal["empty", "low", "moderate", "high", "overflow"]


class PolledReport(BaseModel):
    # The fields of Feature 18's Report (docs/api/locations.yaml) that analytics needs.
    model_config = ConfigDict(extra="ignore")

    # Lengths are those of app/tables.py: a longer value would fail the whole save.
    id: str = Field(min_length=1, max_length=36)
    version: int = Field(ge=1)
    tenant_id: str = Field(min_length=1, max_length=100)
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    amount_bucket: AmountBucket
    waste_type: str = Field(max_length=20)
    status: str = Field(max_length=30)
    # Compared with the period bounds, which carry an offset: a naive time cannot be.
    observed_at: AwareDatetime
    updated_at: AwareDatetime


@dataclass(frozen=True)
class PollResult:
    stored: int
    skipped: int


def _describe(item: Any, exc: ValidationError) -> str:
    # Names the record and the failing fields, never the values themselves.
    ident = item.get("id") if isinstance(item, dict) else None
    version = item.get("version") if isinstance(item, dict) else None
    fields = ", ".join(".".join(map(str, e["loc"])) or "item" for e in exc.errors())
    return f"id={ident!r} version={version!r} invalid fields: {fields}"


class Poller:
    # Rules agreed with Feature 18 in Discussion #196:
    # 1. next updated_since = newest updated_at received minus the overlap;
    # 2. duplicates from the overlap are dropped by (id, version);
    # 3. every page of a poll is read before the watermark moves.
    # An item that does not fit PolledReport is skipped and logged: one bad record must
    # not stop every later poll (review of #149).
    def __init__(
        self,
        read_model: ReadModel,
        client: httpx.Client,
        token: str | None,
        page_size: int,
        overlap: timedelta,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._read_model = read_model
        self._client = client
        self._headers = {"Authorization": f"Bearer {token}"} if token else {}
        self._page_size = page_size
        self._overlap = overlap
        self._now = now

    def poll_once(self) -> PollResult:
        started = self._now()
        state = self._read_model.poll_state()
        params: dict[str, str | int] = {"limit": self._page_size}
        if state.watermark is not None:
            params["updated_since"] = state.watermark.isoformat()
        seen: dict[tuple[str, int], ReportVersion] = {}
        skipped = 0
        cursor: str | None = None
        while True:
            page_params = {**params, "cursor": cursor} if cursor else params
            response = self._client.get("/reports", params=page_params, headers=self._headers)
            response.raise_for_status()
            page = response.json()
            for item in page["items"]:
                try:
                    report = PolledReport.model_validate(item)
                except ValidationError as exc:
                    skipped += 1
                    log.warning("skipped report: %s", _describe(item, exc))
                    continue
                seen[(report.id, report.version)] = ReportVersion(**report.model_dump())
            cursor = page.get("next_cursor")
            if not cursor:
                break
        newest = max((v.updated_at for v in seen.values()), default=None)
        watermark = state.watermark
        if newest is not None:
            candidate = newest - self._overlap
            watermark = candidate if watermark is None else max(watermark, candidate)
        # Writes that began before this poll may still be committing: trust only up to
        # the poll start minus the same overlap.
        self._read_model.save(list(seen.values()), PollState(watermark, started - self._overlap))
        return PollResult(stored=len(seen), skipped=skipped)

    def run(self, interval_seconds: float, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                result = self.poll_once()
                log.info(
                    "poll complete: %d report versions, %d skipped", result.stored, result.skipped
                )
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 401:
                    # LOCATIONS_TOKEN is read once at start-up and is not renewed.
                    log.error(
                        "poll failed: locations answered 401. LOCATIONS_TOKEN is missing or "
                        "expired (Feature 12 access tokens last 15 minutes; the service login "
                        "is #250). Set a new token and restart the poller."
                    )
                else:
                    log.warning("poll failed: %s", exc)
            except (httpx.HTTPError, ValueError, KeyError) as exc:
                # The state is not advanced, so /healthz shows the growing lag.
                log.warning("poll failed: %s", exc)
            stop.wait(interval_seconds)


def main() -> None:
    from app.config import get_settings
    from app.db import get_engine
    from app.readmodel import PostgresReadModel

    logging.basicConfig(level=logging.INFO)
    settings = get_settings()
    with httpx.Client(base_url=settings.locations_service_url, timeout=30) as client:
        poller = Poller(
            PostgresReadModel(get_engine()),
            client,
            settings.locations_token,
            settings.poll_page_size,
            timedelta(seconds=settings.poll_overlap_seconds),
        )
        poller.run(settings.poll_interval_seconds, threading.Event())


if __name__ == "__main__":
    main()
