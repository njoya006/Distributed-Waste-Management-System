# Analytics Service (`services/analytics`)

Objective 3. **Feature 45 (Waste-volume analytics), IMP.** Claim: Discussion #148 ·
PR #149 into `feat/obj3/analytics-volume` · Contract: [`docs/api/analytics.yaml`](../../docs/api/analytics.yaml).

Feature 47 (heatmap & PDF export) is built in the same service, with its own contract
(`docs/api/analytics-export.yaml`, PR #198).

## Tech stack

Within the stack set by CONTRIBUTING.md; exact versions are pinned in `pyproject.toml`.

| Layer | Choice | Version |
|---|---|---|
| Language | Python | 3.11+ (Docker image `python:3.12.8-slim`) |
| Web framework | FastAPI on Uvicorn | 0.115.12 / 0.34.2 |
| Validation and settings | Pydantic v2, pydantic-settings | 2.11.4 / 2.9.1 |
| Database access | SQLAlchemy 2 with the psycopg 3 driver | 2.0.41 / 3.2.9 |
| Database | PostgreSQL 16 + PostGIS 3.4+, own `analytics` schema | Shared instance (`.env.example`) |
| Tests | pytest, HTTPX (in-process ASGI client) | 8.3.5 / 0.28.1 |
| Lint, format, types | Ruff, mypy (strict) | 0.11.8 / 1.15.0 |
| Packaging and running | Docker, Docker Compose v2 | Port `8006` |

## Status

| Part | State |
|---|---|
| API contract | Done: `docs/api/analytics.yaml` |
| Service skeleton and `GET /healthz` | Done |
| Read model | Next: polls Feature 18's `GET /reports?updated_since=…` (agreed in #196), built against a local mock of Feature 18 (lecturer's advice in #111) |
| `summary`, `timeseries` and `areas` endpoints | Built on the read model, after it |
| Role checks | Role names wait for #197; the poller's own login (`service` role) waits for #250 |
| Compose block | `compose-service.yaml`, asked to be added to the root file by Feature 1 (#97, #145) |

## Endpoints

| Endpoint | State | What it does |
|---|---|---|
| `GET /healthz` | Implemented | Database and read-model check, no token, not routed by the gateway |
| `GET /api/v1/analytics/volume/summary` | Contract only | Locations and reports per amount bucket for a period, plus `overflow_share` |
| `GET /api/v1/analytics/volume/timeseries` | Contract only | Reports per amount bucket per day, week or month |
| `GET /api/v1/analytics/volume/areas` | Contract only | GeoJSON geohash cells inside a `bbox`, for charts and the Feature 47 heatmap |

## How it works

- **Own read model.** CONTRIBUTING.md forbids reading another service's database, so analytics
  never queries the `locations` or `requests` schemas. It keeps its own copy of the report data
  (the *read model*) in the `analytics` schema, filled by polling Feature 18's
  `GET /reports?updated_since=…` (#196). This copy can lag behind the live map, so every response
  carries `data_as_of`: the instant up to which the read model is complete (the start of the last
  complete poll, minus a 10-second overlap for writes still committing). Passing the same `as_of`
  to several calls makes them use one snapshot.
- **Locations and reports.** Feature 18 keeps one record per waste location and updates it
  through versions; analytics stores every version it sees. A *location* is counted by its state
  at the end of the period; a *report* is a record whose `observed_at` falls in the period.
  Records marked `invalid` are left out.
- **Health.** `GET /healthz` answers `503` when the database is unreachable or when the read
  model is more than 15 minutes behind (`MAX_READ_MODEL_LAG_SECONDS`). Exactly 15 minutes is
  still healthy. While the read model does not exist, and whenever the database is down,
  `data_as_of` and `lag_seconds` are `null`. The rules are in `app/health.py` (`evaluate`).
- **Access and districts** (per the contract, not built yet). Only `supervisor` and `admin`
  tokens are allowed. Results are limited to the caller's `tenant_id`; only an `admin` may read
  another district.
- **Amount buckets.** `empty`, `low`, `moderate`, `high`, `overflow` as in the README palette,
  plus `unknown` for a location unchanged for more than 7 days.
- **Limits.** A period of at most 366 days, at most 400 time-series intervals and at most 5000
  area cells, so no single request can run an unbounded aggregation.

## Run it

From this folder:

```bash
python -m venv .venv
.venv/Scripts/pip install -e ".[dev]"      # Windows; use .venv/bin/ on Linux/macOS
.venv/Scripts/uvicorn app.main:app --port 8006
```

Then `curl -i http://localhost:8006/healthz`. With no database it answers `503` and
`{"status":"degraded","data_as_of":null,"lag_seconds":null}` after the connection limit
(`DB_CONNECT_TIMEOUT_SECONDS`, 2 s per address; about 4 s for `localhost`, which has two). Point `DATABASE_URL` at a
reachable PostgreSQL to get `200`. The OpenAPI page is at http://localhost:8006/docs.

In Docker Compose the service is built from this folder's `Dockerfile` and listens on `8006`
(8000–8005 are used by other services). The block to add to the root `docker-compose.yml` is
[`compose-service.yaml`](compose-service.yaml).

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `DATABASE_URL` (or `ANALYTICS_DATABASE_URL`) | `postgresql+psycopg://dwms:change-me-local-dev-only@localhost:5432/dwms` | Set by Compose. Any `postgresql+…://` driver (e.g. `asyncpg` from `.env.example`) is switched to `psycopg` |
| `DB_SCHEMA` (or `ANALYTICS_DB_SCHEMA`) | `analytics` | This service's schema, used once the read model exists |
| `MAX_READ_MODEL_LAG_SECONDS` | `900` | Read-model lag above which `/healthz` answers `503` |
| `DB_CONNECT_TIMEOUT_SECONDS` | `2` | Limit for one connection attempt, so a missing database is reported instead of hanging |

## Code layout

| Path | Contents |
|---|---|
| `app/main.py` | `create_app()`: builds the FastAPI app and includes each router |
| `app/config.py` | Settings read from environment variables |
| `app/db.py` | Database engine, created on first use |
| `app/health.py` | `GET /healthz` and its rules |
| `tests/` | Unit tests; `conftest.py` replaces the database with a fake |

Each feature in this service keeps its endpoints in its own router module (Feature 45:
`app/volume.py`, Feature 47: its own module) and adds one `include_router` line to `main.py`,
so the two PRs do not edit the same files.

## Checks

```bash
python -m pytest -q          # 13 tests: health rules, lag limit, settings, connection limit
ruff check . && ruff format --check .
mypy app tests               # strict
```

Not yet done: building the Docker image and running against a live PostgreSQL database.

## For the Feature 45 documenter

The tutorial and the ADR (`docs/obj3/analytics-adr`) belong to the Feature 45 DOC role. To
keep them aligned with the code:

- **Sources of truth.** Behaviour: [`docs/api/analytics.yaml`](../../docs/api/analytics.yaml).
  Running and configuration: this README. If the docs and the code disagree, comment on PR #149
  and the code or contract will be fixed, rather than documenting around it.
- **Same words everywhere.** *Amount bucket*, *read model*, *`data_as_of`*, *location* (counted
  once, by its latest report) versus *report* (every submission), *geohash cell*, *district*
  (`tenant_id`).
- **Decisions for the ADR.** This table is updated in PR #149 whenever one changes.

| Decision | Status | Where it is discussed or defined |
|---|---|---|
| Own read model instead of reading the `locations` schema | Decided | CONTRIBUTING.md rule; contract, "Freshness" |
| Read model filled by polling `GET /reports?updated_since=…` (overlap 10 s, de-duplicate by `(id, version)`, read every page); events may replace it later | Decided | #196, #51 |
| `data_as_of` = instant the read model is complete up to; `as_of` pins one snapshot | Decided | Contract 0.2.0, "Freshness"; review on #149 |
| `locations` by state at the end of the period, `reports` by `observed_at`; `invalid` records left out | Decided | Contract 0.2.0, "Locations vs reports"; #196 |
| Heatmap weight defined once, by Feature 47, from `by_bucket` | Decided | `docs/api/analytics-export.yaml` (#198); review on #149 |
| `bbox` optional (district extent by default); `TOO_MANY_CELLS` gives a `suggested_precision` | Decided | Contract 0.2.0, `/volume/areas`; review on #149 |
| Locations per bucket over time (not only reports) | **Open**, later version | Review on #149 |
| How the poller logs in (`service` role, client credentials) | **Open** | #250 |
| Geohash cells for areas (precision 4–7, at most 5000 cells) | Decided | Contract, `/volume/areas` |
| Limits: 366 days, 400 intervals | Decided | Contract, `To` parameter and `/volume/timeseries` |
| `/healthz` answers `503` above 15 minutes of lag | Decided | Contract, `/healthz`; `app/health.py` |
| `unknown` bucket for no report in 7 days | Decided | README palette ("Unknown / stale"); contract |
| Role names allowed to read analytics (`supervisor`, `admin`) | **Open** | #172, #197 |
