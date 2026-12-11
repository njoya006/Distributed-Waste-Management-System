# Stand-in for Feature 18's GET /reports (docs/api/locations.yaml in PR #95), so analytics
# can be built and tested before the real service runs (lecturer's advice, Discussion #111).
import base64
import random
import threading
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import FastAPI, Header, HTTPException, Query

BUCKETS = ["empty", "low", "moderate", "high", "overflow"]
WASTE_TYPES = ["household", "plastic", "organic", "construction", "electronic", "hazardous"]
# Douala: two districts side by side.
DISTRICTS = {
    "district-douala-01": (9.68, 4.02, 9.74, 4.08),
    "district-douala-02": (9.74, 4.02, 9.80, 4.08),
}


def _iso(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


class ReportStore:
    def __init__(self, seed: int = 45) -> None:
        self._random = random.Random(seed)
        self._reports: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    def add(self, tenant_id: str, observed_at: datetime, now: datetime) -> dict[str, Any]:
        min_lon, min_lat, max_lon, max_lat = DISTRICTS[tenant_id]
        rnd = self._random
        report: dict[str, Any] = {
            "id": str(uuid.UUID(int=rnd.getrandbits(128), version=4)),
            "tenant_id": tenant_id,
            "latitude": round(rnd.uniform(min_lat, max_lat), 6),
            "longitude": round(rnd.uniform(min_lon, max_lon), 6),
            "accuracy_m": rnd.choice([5, 8, 12, None]),
            "location_source": rnd.choice(["gps", "gps", "manual_pin"]),
            "amount_bucket": rnd.choices(BUCKETS, weights=[1, 3, 4, 3, 1])[0],
            "waste_type": rnd.choice(WASTE_TYPES),
            "description": None,
            "status": "open",
            "reporter": {"id": str(rnd.randint(1, 60)), "role": "field_agent"},
            "observed_at": _iso(observed_at),
            "created_at": _iso(now),
            "updated_at": _iso(now),
            "version": 1,
        }
        with self._lock:
            self._reports[report["id"]] = report
        return report

    def update(self, report_id: str, now: datetime, **changes: Any) -> None:
        with self._lock:
            report = self._reports[report_id]
            report.update(changes, version=report["version"] + 1, updated_at=_iso(now))

    def seed(self, count: int, now: datetime) -> None:
        rnd = self._random
        for _ in range(count):
            tenant = rnd.choice(list(DISTRICTS))
            observed = now - timedelta(days=rnd.uniform(0, 30))
            created = min(now, observed + timedelta(seconds=rnd.randint(1, 600)))
            report = self.add(tenant, observed, created)
            roll = rnd.random()
            if roll < 0.25:  # a field agent later re-estimates the amount
                self.update(report["id"], now, amount_bucket=rnd.choice(BUCKETS))
            elif roll < 0.30:  # spam or duplicate
                self.update(report["id"], now, status="invalid")

    def activity(self, new: int, changed: int, now: datetime) -> None:
        rnd = self._random
        for _ in range(new):
            self.add(rnd.choice(list(DISTRICTS)), now, now)
        ids = list(self._reports)
        for report_id in rnd.sample(ids, min(changed, len(ids))):
            self.update(report_id, now, amount_bucket=rnd.choice(BUCKETS))

    def list(self, updated_since: datetime | None) -> list[dict[str, Any]]:
        with self._lock:
            rows = [dict(r) for r in self._reports.values()]
        if updated_since is not None:
            rows = [r for r in rows if datetime.fromisoformat(r["updated_at"]) > updated_since]
        # Feature 18 pages newest first by created_at.
        return sorted(rows, key=lambda r: (r["created_at"], r["id"]), reverse=True)


def create_mock(store: ReportStore) -> FastAPI:
    app = FastAPI(title="Feature 18 stand-in (lab only)")

    @app.get("/reports")
    def list_reports(
        authorization: Annotated[str | None, Header()] = None,
        updated_since: datetime | None = None,
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        if not (authorization or "").lower().startswith("bearer "):
            raise HTTPException(401, "token required")
        offset = int(base64.urlsafe_b64decode(cursor).decode()) if cursor else 0
        rows = store.list(updated_since)
        page = rows[offset : offset + limit]
        more = offset + limit < len(rows)
        next_cursor = base64.urlsafe_b64encode(str(offset + limit).encode()).decode()
        return {"items": page, "next_cursor": next_cursor if more else None}

    @app.post("/lab/activity")
    def simulate(new: int = 5, changed: int = 5) -> dict[str, int]:
        store.activity(new, changed, datetime.now(UTC))
        return {"new": new, "changed": changed}

    return app
