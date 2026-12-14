# Waste-volume analytics (Feature 45)

**Service:** `analytics` · **Owner (IMP):** Njoya Medin Praise Alambi, `njoya006` · **Status:** draft (PR [#149](https://github.com/sas-bergson/Distributed-Waste-Management-System/pull/149), not merged)

## Purpose

Feature 45 gives supervisors and admins figures on the waste volume of their district: how
many waste locations are in each amount bucket, how many reports arrived per day, week or
month, and which areas are the fullest. Feature 47 (heatmap and PDF export) builds its
outputs from the same figures, and the admin and analytics UI (Feature 42) displays them.

## Where it fits

```mermaid
flowchart LR
  UI["Dashboard (Feature 42)<br/>Export (Feature 47)"] -->|"GET /api/v1/analytics/volume/..."| Gateway
  Gateway --> API["analytics<br/>(API, any number)"]
  API -.->|"token keys (JWKS)"| Gateway
  API --> DB[("analytics-db<br/>schema analytics")]
  Poller["analytics-poller<br/>(exactly one)"] --> DB
  Poller -->|"GET /reports?updated_since=..."| Locations["locations<br/>(Feature 18)"]
```

- **Gateway → analytics API.** The gateway routes `/api/v1/analytics/...`, checks the rate
  limits and sets `X-Request-Id`. The API checks the token itself (RS256, Feature 12) with the
  keys published by the gateway at `AUTH_JWKS_URL`.
- **Poller → locations.** The poller reads Feature 18's `GET /reports?updated_since=…` with a
  bearer token, page by page, as agreed in
  [Discussion #196](https://github.com/sas-bergson/Distributed-Waste-Management-System/discussions/196).
- **Poller → analytics-db.** It applies the migrations (`alembic upgrade head`) and then writes
  the read model. The API containers only read it.
- Analytics never reads the `locations` or `requests` databases; it keeps its own copy of the
  report data, the *read model*.

## API

<swagger-ui src="../../api/analytics.yaml"/>

| Endpoint | Returns |
|---|---|
| `GET /api/v1/analytics/volume/summary` | Locations and reports per amount bucket for a period, and `overflow_share` |
| `GET /api/v1/analytics/volume/timeseries` | Reports per amount bucket per `day`, `week` or `month`, in a time zone (default `Africa/Douala`) |
| `GET /api/v1/analytics/volume/areas` | GeoJSON geohash cells (precision 4–7), optionally inside a `bbox`, with the dominant bucket of each |
| `GET /healthz` | Database and read-model check; no token; not routed by the gateway |

What the specification does not show on its own:

- **Who may call it.** The token's `role` must be one of the ADR-0001 roles decided in
  [#197](https://github.com/sas-bergson/Distributed-Waste-Management-System/issues/197):
  `citizen`, `field_agent`, `supervisor`, `admin`, `sensor`. Only `supervisor` and `admin` may
  read analytics (`ANALYTICS_ROLES`); any other role, known or not, receives `403`. Results are
  limited to the token's `tenant_id`; only an `admin` may pass `tenant_id` to read another
  district.
- **Locations and reports.** Feature 18 keeps one record per waste location and updates it
  through versions; analytics stores every version it receives. A *location* is counted once,
  by its state at the end of the period. A *report* is a record whose `observed_at` falls in the
  period, counted with the bucket it was first reported with. Records whose state is `invalid`
  are left out of both. A location unchanged for more than 7 days counts as `unknown`.
- **Consistent answers.** Every response carries `data_as_of`, the instant up to which the read
  model is complete. The end of the period is the earliest of `to`, `as_of` and `data_as_of`, so
  calling again with `as_of` set to a returned `data_as_of` returns the same numbers. Feature 47
  passes one `as_of` to every call that goes into one PDF.
- **Ordering.** `timeseries` points are in time order; each starts at local midnight in `tz`,
  and weeks start on Monday. `areas` features are sorted by geohash.
- **Pagination.** None: every answer is bounded instead. A period is at most 366 days, a time
  series at most 400 intervals, and `areas` at most 5000 cells (`TOO_MANY_CELLS` otherwise, with a
  `suggested_precision`).
- **Idempotency.** Every endpoint is a `GET` and changes nothing (`x-audit-required: false`).
- **Rate limits.** 60 requests per minute per caller, 30 for `areas` (`x-rate-limit`), enforced
  by the gateway, not by this service.
- **Caching.** Successful answers are `Cache-Control: private, max-age=60` with
  `Vary: Authorization`, because they depend on the caller's token. Errors are `no-store`.
- **Request id.** Every response carries `X-Request-Id`: the gateway's value when it is safe
  (letters, digits, `.`, `_`, `-`, at most 64 characters), otherwise a new ULID. Every error body
  repeats it as `request_id`.

## Data model

Schema `analytics` (setting `ANALYTICS_DB_SCHEMA`), created by migration
`0001_create_read_model`. In Docker Compose it lives in its own PostGIS container,
`analytics-db`.

**`report_versions`**: one row per report version received, so a past state can be rebuilt
for `as_of`.

| Column | Type | Notes |
|---|---|---|
| `id` | `varchar(36)` | Feature 18 report id; primary key with `version` |
| `version` | `integer` | Feature 18 version |
| `tenant_id` | `varchar(100)` | District |
| `latitude`, `longitude` | `double precision` | WGS 84 |
| `location` | `geometry(Point, 4326)` | GiST index, for `bbox` |
| `amount_bucket` | `varchar(20)` | `empty`, `low`, `moderate`, `high`, `overflow` |
| `waste_type` | `varchar(20)` | |
| `status` | `varchar(30)` | `invalid` records are left out of the figures |
| `observed_at`, `updated_at` | `timestamptz` | |

Indexes: `(tenant_id, updated_at)`, `(tenant_id, observed_at)` and the GiST index on
`location`.

**`poll_state`**: a single row (`id = 1`) with `watermark` (where the next poll starts: the
newest `updated_at` received minus 10 seconds) and `data_as_of` (the start of the last complete
poll minus the same 10 seconds).

**Polling rules** (Discussion #196): each poll reads every page (`next_cursor`), drops repeats
by `(id, version)`, and saves the rows and the new state in one transaction. A failed poll saves
nothing. An item that does not fit the expected report (a bucket outside the palette,
coordinates out of range, a time without an offset, a missing field or a value longer than its
column) is skipped and logged with its `id`, `version` and the names of the failing fields, never
their values; the rest of the poll is saved. The service publishes no events.

## Configuration

| Variable | Required | Default | Meaning |
|---|---|---|---|
| `DATABASE_URL` (or `ANALYTICS_DATABASE_URL`) | yes, outside local tests | `postgresql+psycopg://dwms:change-me-local-dev-only@localhost:5432/dwms` | Read-model database. Any `postgresql+…://` driver, such as `asyncpg` from `.env.example`, is switched to `psycopg` |
| `ANALYTICS_DB_SCHEMA` (or `DB_SCHEMA`) | no | `analytics` | This service's schema |
| `AUTH_JWKS_URL` | API: this or `AUTH_PUBLIC_KEY` | none | Feature 12's public keys; cached for an hour |
| `AUTH_PUBLIC_KEY` | API: this or `AUTH_JWKS_URL` | none | One PEM public key. With neither, `volume` calls answer `503 AUTH_UNAVAILABLE` |
| `JWT_ISSUER`, `JWT_AUDIENCE` | no | `dwms-auth-service`, `dwms-microservices` | Expected `iss` and `aud` |
| `JWT_LEEWAY_SECONDS` | no | `30` | Clock difference tolerated on `exp` and `iat` |
| `ANALYTICS_ROLES` | no | `supervisor,admin` | Roles allowed to read; only ADR-0001 role names are accepted, otherwise the service does not start |
| `MAX_READ_MODEL_LAG_SECONDS` | no | `900` | Lag above which `/healthz` answers `503` |
| `DB_CONNECT_TIMEOUT_SECONDS` | no | `2` | Limit for one connection attempt |
| `READ_MODEL_BACKEND` | no | `postgres` | `memory` is for the tests and the local lab only |
| `LOCATIONS_SERVICE_URL` | poller | `http://locations:8001` | Feature 18's base URL |
| `LOCATIONS_TOKEN` | poller | none | Bearer token sent to Feature 18; see the limits below |
| `POLL_INTERVAL_SECONDS` | no | `30` | Pause between polls |
| `POLL_OVERLAP_SECONDS` | no | `10` | Overlap for writes still committing |
| `POLL_PAGE_SIZE` | no | `500` | `limit` per page (Feature 18 allows at most 500) |

## Errors

Every error is an `ErrorEnvelope`, sent with `Cache-Control: no-store`:

```json
{
  "error": {
    "code": "FORBIDDEN",
    "message": "The role 'citizen' cannot read analytics.",
    "request_id": "01HVXL7Q3M2K9T5R8B1C4D6E0F"
  }
}
```

| Code | HTTP status | When |
|---|---|---|
| `VALIDATION_ERROR` | 400 | A parameter is missing or malformed: a time without an offset, `to` not after `from`, an unknown `waste_type` or `tz`, a bad `bbox`, `precision` outside 4–7 |
| `RANGE_TOO_LARGE` | 400 | The period is longer than 366 days, or the time series would have more than 400 intervals |
| `TOO_MANY_CELLS` | 400 | `areas` would return more than 5000 cells; `details` gives `cell_count`, `max_cells` and `suggested_precision` |
| `AS_OF_NOT_AVAILABLE` | 400 | `as_of` is later than `data_as_of`; `details.data_as_of` gives the latest allowed value |
| `UNAUTHORIZED` | 401 | No bearer token, a token failing a check (signature, `iss`, `aud`, `exp`), or a token without `role` or `tenant_id` |
| `FORBIDDEN` | 403 | A role other than `supervisor` or `admin`, a role that is not an ADR-0001 role, or another district's `tenant_id` for a non-admin |
| `READ_MODEL_NOT_READY` | 503 | The first poll has not finished, so there is no `data_as_of` yet |
| `AUTH_UNAVAILABLE` | 503 | No token key is configured, or the JWKS cannot be fetched |
| `SERVICE_DEGRADED` | 503 | `/healthz` only: the database cannot be read, or the read model is more than 15 minutes behind; `details` holds the health figures |
| `INTERNAL_SERVER_ERROR` | 500 | An unexpected error; it is logged with the `request_id`, and the message does not expose its cause |

## Run and test locally

**Before you start:** Python 3.11 or later. From the repository root:

```bash
cd services/analytics
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
python -m pip install -e ".[dev]"
```

**Local lab (no database, no Docker).** It starts a stand-in of Feature 18's `GET /reports` on
port `8001` with 300 made-up reports in two Douala districts, the analytics API on `8006`, and
a poller every 5 seconds, with the read model in memory:

```bash
python -m lab.run
```

It prints a `supervisor` token, a `citizen` token (which receives `403`) and example `curl`
commands. `POST http://localhost:8001/lab/activity?new=10&changed=10` adds and changes reports;
they appear after the next poll. The lab is not copied into the Docker image.

**With a database.** Set `DATABASE_URL`, then:

```bash
alembic upgrade head                                   # creates the analytics schema
LOCATIONS_TOKEN=<YOUR_ADMIN_TOKEN> python -m app.poller
AUTH_PUBLIC_KEY="$(cat public.pem)" uvicorn app.main:app --port 8006
```

**Checks.**

```bash
python -m pytest -q
ruff check . && ruff format --check .
mypy app tests lab                                     # strict
```

The unit tests cover the counting rules, every endpoint (values, errors, roles, districts,
`as_of`, each response checked against the contract's schemas), the request id, the DWMS
contract rules, the poller (paging, overlap, watermark, failures, skipped items), the token
checks, and the SQL of the PostgreSQL read model and of the migration (compiled, not run).
Integration and end-to-end tests belong to the Feature 45 TEST role.

## Limits and known gaps

- **Not yet run against real infrastructure.** The Docker image has not been built, the read
  model has not run on a live PostgreSQL (so no `EXPLAIN ANALYZE` yet), and the poller has only
  polled the local stand-in of Feature 18.
- **The poller's token expires.** `LOCATIONS_TOKEN` is read once at start-up and is not renewed.
  A Feature 12 access token lasts 15 minutes (ADR-0001), so after that every poll gets `401`;
  the poller logs that the token is missing or expired, and after 15 minutes of lag `/healthz`
  answers `503`. Restarting with a new token is the only remedy until the service login of
  [#250](https://github.com/sas-bergson/Distributed-Waste-Management-System/issues/250) exists.
- **Skipped items are only in the logs.** Each poll's log line gives the number skipped;
  `/healthz` does not show it. A skipped version is read again once Feature 18 writes a valid
  one.
- **Open contract points.** The path prefix (`/api/v1` here, `/v1/api` in other services) waits
  for one answer in
  [#293](https://github.com/sas-bergson/Distributed-Waste-Management-System/issues/293). Error
  codes are `UPPER_SNAKE_CASE` here and `snake_case` in the gateway.
- **No `/metrics` endpoint yet** for the Prometheus stack of Platform Observability (PR #188).
- **Provisional values:** the rate limits (60 and 30 per minute), the 60-second cache, and the
  limits of 366 days, 400 intervals and 5000 cells.
- **Later version:** locations per bucket over time (only reports are given per interval now).

## Related

- Contract: [`docs/api/analytics.yaml`](../../api/analytics.yaml) (version 0.3.1).
- Pull request: [#149](https://github.com/sas-bergson/Distributed-Waste-Management-System/pull/149),
  into the module branch `feat/obj3/analytics-volume`; code in `services/analytics/`.
- Roles: ADR-0001 as decided in
  [#197](https://github.com/sas-bergson/Distributed-Waste-Management-System/issues/197).
- Polling agreement with Feature 18:
  [Discussion #196](https://github.com/sas-bergson/Distributed-Waste-Management-System/discussions/196).
- Feature 45 ADR and guide: written by the Feature 45 DOC role (module branch
  `docs/obj3/analytics-adr`; guides in `docs/analytics/guides/`).
- Feature 47 (heatmap and PDF export), same service: `docs/api/analytics-export.yaml` and
  `docs/analytics/reference/export.md`, PR
  [#198](https://github.com/sas-bergson/Distributed-Waste-Management-System/pull/198).
