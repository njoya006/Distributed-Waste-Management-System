import logging
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import httpx
from pydantic import BaseModel, ConfigDict

from app.readmodel import PollState, ReadModel, ReportVersion

log = logging.getLogger(__name__)


class PolledReport(BaseModel):
    # The fields of Feature 18's Report (docs/api/locations.yaml) that analytics needs.
    model_config = ConfigDict(extra="ignore")

    id: str
    version: int
    tenant_id: str
    latitude: float
    longitude: float
    amount_bucket: str
    waste_type: str
    status: str
    observed_at: datetime
    updated_at: datetime


class Poller:
    # Rules agreed with Feature 18 in Discussion #196:
    # 1. next updated_since = newest updated_at received minus the overlap;
    # 2. duplicates from the overlap are dropped by (id, version);
    # 3. every page of a poll is read before the watermark moves.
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

    def poll_once(self) -> int:
        started = self._now()
        state = self._read_model.poll_state()
        params: dict[str, str | int] = {"limit": self._page_size}
        if state.watermark is not None:
            params["updated_since"] = state.watermark.isoformat()
        seen: dict[tuple[str, int], ReportVersion] = {}
        cursor: str | None = None
        while True:
            page_params = {**params, "cursor": cursor} if cursor else params
            response = self._client.get("/reports", params=page_params, headers=self._headers)
            response.raise_for_status()
            page = response.json()
            for item in page["items"]:
                report = PolledReport.model_validate(item)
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
        return len(seen)

    def run(self, interval_seconds: float, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                count = self.poll_once()
                log.info("poll complete: %d report versions", count)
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
