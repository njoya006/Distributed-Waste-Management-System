# Analytics Service (`services/analytics`)

Objective 3. **Feature 45 (Waste-volume analytics), IMP.** Claim: Discussion #148 ·
PR #149 into `feat/obj3/analytics-volume` · Contract: [`docs/api/analytics.yaml`](../../docs/api/analytics.yaml) (0.3.0).

Feature 47 (heatmap & PDF export) is built in the same service, with its own contract
(`docs/api/analytics-export.yaml`, PR #198).

## Tech stack

Within the stack set by CONTRIBUTING.md; exact versions are pinned in `pyproject.toml`.

| Layer | Choice | Version |
|---|---|---|
| Language | Python | 3.11+ (Docker image `python:3.12.8-slim`) |
| Web framework | FastAPI on Uvicorn | 0.115.12 / 0.34.2 |
| Validation and settings | Pydantic v2, pydantic-settings | 2.11.4 / 2.9.1 |
| Database access | SQLAlchemy 2 with the psycopg 3 driver, GeoAlchemy2 | 2.0.41 / 3.2.9 / 0.17.1 |
| Schema migrations | Alembic | 1.15.2 |
| Database | PostgreSQL 16 + PostGIS 3.4+, own `analytics` schema | Shared instance (`.env.example`) |
| Token checks | PyJWT (RS256) | 2.10.1 |
| HTTP client (poller) | HTTPX | 0.28.1 |
| Tests | pytest, HTTPX (in-process ASGI client), openapi-schema-validator | 8.3.5 / 0.28.1 / 0.9.0 |
| Lint, format, types | Ruff, mypy (strict) | 0.11.8 / 1.15.0 |
| Packaging and running | Docker, Docker Compose v2 | Port `8006` |

## Status

| Part | State |
|---|---|
| API contract | Done: `docs/api/analytics.yaml` 0.3.0, following the DWMS contract rules of Class 03 |
| Read model (`analytics` schema) and its migration | Done |
| Poller of Feature 18's `GET /reports?updated_since=…` (#196) | Done, tested against a local stand-in of Feature 18 (lecturer's advice in #111) |
| `summary`, `timeseries` and `areas` endpoints | Done |
| Token and role checks | Done; role names are a setting until #197 settles them |
| Poller's own login (`service` role) | Waits for #250; an `admin` token is used meanwhile |
| Compose block | `compose-service.yaml`, asked to be added to the root file by Feature 1 (#97, #145) |
| Run against a live PostgreSQL and the real Feature 18 | Not yet: see "Checks" |

## Endpoints

| Endpoint | What it does |
|---|---|
| `GET /healthz` | Database and read-model check, no token, not routed by the gateway |
| `GET /api/v1/analytics/volume/summary` | Locations and reports per amount bucket for a period, plus `overflow_share` |
| `GET /api/v1/analytics/volume/timeseries` | Reports per amount bucket per day, week or month, in a time zone (default `Africa/Douala`) |
| `GET /api/v1/analytics/volume/areas` | GeoJSON geohash cells (optionally inside a `bbox`), for charts and the Feature 47 heatmap |

The three `volume` endpoints need a `Bearer` token and answer with `Cache-Control: private,
max-age=60` and `Vary: Authorization` (the figures depend on the caller's token).

Every response carries `X-Request-Id`: the gateway's value, or a new ULID when the request has
none. Every error (`4xx`, `5xx`, including `/healthz`'s `503`) is the contract's `ErrorEnvelope`,
`{"error": {"code", "message", "request_id", "details"?}}`, sent with `Cache-Control: no-store`.
`request_id` is the same id, and the log line of an unexpected error carries it too.

In the contract every operation is tagged `obj3` and declares `x-tenant-scoped`,
`x-audit-required` (`false`: every endpoint only reads) and, for those routed by the gateway,
`x-rate-limit` (60 requests per minute; 30 for `areas`, the costliest).

## How it works

- **Two processes.** The *poller* (`python -m app.poller`, one container) fills the read model;
  the *API* (`uvicorn app.main:app`, any number of containers) only reads it. The poller
  container also applies the database migrations (`alembic upgrade head`) before it starts, so
  several API containers never race to change the schema.
- **Own read model.** CONTRIBUTING.md forbids reading another service's database, so analytics
  never queries the `locations` or `requests` schemas. It keeps its own copy of the report data
  (the *read model*) in the `analytics` schema: table `report_versions`, one row per
  `(id, version)`, with a PostGIS point and a GiST index; table `poll_state`, one row.
- **Polling (#196).** Each poll asks for `updated_since` = the last watermark, reads every page
  (`next_cursor`), drops repeats by `(id, version)`, then saves the rows and the new state in one
  transaction. The next watermark is the newest `updated_at` received minus 10 seconds, so a
  write still committing is not missed. A failed poll saves nothing; `/healthz` then shows the
  lag growing.
- **`data_as_of`.** The instant up to which the read model is complete: the start of the last
  complete poll minus the same 10 seconds. A response never uses a change after its `data_as_of`,
  so calling again with `as_of` set to that value returns the same numbers. Feature 47 passes one
  `as_of` to every call of a report.
- **Locations and reports.** Feature 18 keeps one record per waste location and updates it
  through versions; analytics stores every version it sees. A *location* is counted by its state
  at the end of the period (the earliest of `to`, `as_of` and `data_as_of`); a *report* is a
  record whose `observed_at` falls in the period, counted with the bucket it was first reported
  with. Records whose state is `invalid` are left out of both.
- **Access and districts.** The token must be signed by Feature 12 (RS256, issuer
  `dwms-auth-service`, audience `dwms-microservices`). Allowed roles: `ANALYTICS_ROLES`
  (`supervisor,admin` until #197). Results are limited to the caller's `tenant_id`; only an
  `admin` may read another district.
- **Health.** `GET /healthz` answers `503` (`SERVICE_DEGRADED`, with the health figures in
  `details`) when the database is unreachable or when the read model is more than 15 minutes
  behind (`MAX_READ_MODEL_LAG_SECONDS`). Exactly 15 minutes is still healthy. Before the first
  poll, and whenever the database is down, `data_as_of` and `lag_seconds` are `null`. The rules are in `app/health.py` (`evaluate`).
- **Amount buckets.** `empty`, `low`, `moderate`, `high`, `overflow` as in the README palette,
  plus `unknown` for a location unchanged for more than 7 days.
- **Limits.** A period of at most 366 days, at most 400 time-series intervals and at most 5000
  area cells (precision 4–7), so no single request can run an unbounded aggregation.

## Run it

From this folder:

```bash
python -m venv .venv
.venv/Scripts/pip install -e ".[dev]"      # Windows; use .venv/bin/ on Linux/macOS
```

**Local lab (no database, no Docker).** Starts a stand-in of Feature 18's `GET /reports` on
`8001` with 300 made-up reports in two Douala districts, the analytics API on `8006`, and the
poller every 5 seconds, with the read model kept in memory. It prints a `supervisor` token and a
`citizen` token (the second gets `403`) and example `curl` commands:

```bash
.venv/Scripts/python -m lab.run
```

`POST http://localhost:8001/lab/activity?new=10&changed=10` adds reports and re-estimates; they
appear in the API after the next poll. The lab (`lab/`) is not copied into the Docker image.

**With a database.** Set `DATABASE_URL`, then:

```bash
.venv/Scripts/alembic upgrade head                       # creates the analytics schema
LOCATIONS_TOKEN=<admin token> .venv/Scripts/python -m app.poller
AUTH_PUBLIC_KEY="$(cat public.pem)" .venv/Scripts/uvicorn app.main:app --port 8006
```

In Docker Compose both containers are built from this folder's `Dockerfile`: `analytics` (API,
port `8006`; 8000–8005 are used by other services) and `analytics-poller`. The block to add to
the root `docker-compose.yml` is [`compose-service.yaml`](compose-service.yaml).

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `DATABASE_URL` (or `ANALYTICS_DATABASE_URL`) | `postgresql+psycopg://dwms:change-me-local-dev-only@localhost:5432/dwms` | Set by Compose. Any `postgresql+…://` driver (e.g. `asyncpg` from `.env.example`) is switched to `psycopg` |
| `DB_SCHEMA` (or `ANALYTICS_DB_SCHEMA`) | `analytics` | This service's schema |
| `MAX_READ_MODEL_LAG_SECONDS` | `900` | Read-model lag above which `/healthz` answers `503` |
| `DB_CONNECT_TIMEOUT_SECONDS` | `2` | Limit for one connection attempt, so a missing database is reported instead of hanging |
| `READ_MODEL_BACKEND` | `postgres` | `memory` is for the tests and the lab only |
| `AUTH_JWKS_URL` | none | Feature 12's public keys (JWKS); cached for an hour |
| `AUTH_PUBLIC_KEY` | none | Or one PEM public key. With neither set, `volume` calls answer `503 AUTH_UNAVAILABLE` |
| `JWT_ISSUER`, `JWT_AUDIENCE` | `dwms-auth-service`, `dwms-microservices` | Expected `iss` and `aud` (Feature 12, PR #98) |
| `JWT_LEEWAY_SECONDS` | `30` | Clock difference tolerated on `exp` and `iat` |
| `ANALYTICS_ROLES` | `supervisor,admin` | Roles allowed to read analytics (#197) |
| `LOCATIONS_SERVICE_URL` | `http://locations:8001` | Poller: Feature 18's base URL |
| `LOCATIONS_TOKEN` | none | Poller: token sent to Feature 18 (`admin` until #250) |
| `POLL_INTERVAL_SECONDS` | `30` | Poller: pause between polls |
| `POLL_OVERLAP_SECONDS` | `10` | Poller: overlap for writes still committing |
| `POLL_PAGE_SIZE` | `500` | Poller: `limit` per page (Feature 18 allows at most 500) |

## Code layout

| Path | Contents |
|---|---|
| `app/main.py` | `create_app()`: builds the FastAPI app and includes each router |
| `app/config.py` | Settings read from environment variables |
| `app/db.py` | Database engine, created on first use |
| `app/tables.py` | The read-model tables (SQLAlchemy) |
| `app/readmodel.py` | Read-model interface, its PostgreSQL version (`DISTINCT ON`, PostGIS) and in-memory version |
| `app/poller.py` | The poller process |
| `app/aggregate.py` | Counting: buckets, intervals, geohash cells (no database code) |
| `app/geohash.py` | Geohash encode and cell centre |
| `app/auth.py` | Token and role checks |
| `app/errors.py` | The contract's `ErrorEnvelope` for every error |
| `app/requestid.py` | `X-Request-Id`: kept from the gateway or created (ULID), echoed on every response |
| `app/volume.py` | Feature 45's three endpoints |
| `app/health.py` | `GET /healthz` and its rules |
| `alembic/` | Migration `0001_create_read_model` (reversible) |
| `lab/` | Feature 18 stand-in, test tokens, local lab runner; not in the image |
| `tests/` | Unit tests, using the in-memory read model, the Feature 18 stand-in and test tokens |

Each feature in this service keeps its endpoints in its own router module (Feature 45:
`app/volume.py`, Feature 47: its own module) and adds one `include_router` line to `main.py`,
so the two PRs do not edit the same files. Feature 47 can reuse `ReadModel` and `aggregate`.

## Checks

```bash
python -m pytest -q          # 102 tests
ruff check . && ruff format --check .
mypy app tests lab           # strict
```

The tests cover the counting rules, the API (values, errors, roles, districts, `as_of`, and
every response checked against the contract's schemas), the request id, the contract rules
(tags, extension flags, naming, every error an `ErrorEnvelope`, every code the service sends
listed in the contract), the poller (paging, overlap, watermark,
failure), the token checks, the SQL the PostgreSQL read model sends (compiled, not run) and the
migration's SQL (offline). Integration and end-to-end tests belong to the Feature 45 TEST role.

Not yet done: building the Docker image, running against a live PostgreSQL database (so no
`EXPLAIN ANALYZE` yet), and polling the real Feature 18 service.

## For the Feature 45 documenter

The tutorial and the ADR (`docs/obj3/analytics-adr`) belong to the Feature 45 DOC role. To
keep them aligned with the code:

- **Sources of truth.** Behaviour: [`docs/api/analytics.yaml`](../../docs/api/analytics.yaml).
  Running and configuration: this README. If the docs and the code disagree, comment on PR #149
  and the code or contract will be fixed, rather than documenting around it.
- **Same words everywhere.** *Amount bucket*, *read model*, *poller*, *`data_as_of`*,
  *location* (counted once, by its state at the end of the period) versus *report* (every
  submission), *geohash cell*, *district* (`tenant_id`).
- **Decisions for the ADR.** This table is updated in PR #149 whenever one changes.

| Decision | Status | Where it is discussed or defined |
|---|---|---|
| Own read model instead of reading the `locations` schema | Decided | CONTRIBUTING.md rule; contract, "Freshness" |
| Read model filled by polling `GET /reports?updated_since=…` (overlap 10 s, de-duplicate by `(id, version)`, read every page); events may replace it later | Decided | #196, #51 |
| One poller process applies migrations; API containers only read | Decided | This README, "How it works"; `compose-service.yaml` |
| Every version kept, so `as_of` can rebuild a past state | Decided | Contract, "Locations vs reports" |
| `data_as_of` = instant the read model is complete up to; answers never go past it; `as_of` pins one snapshot | Decided | Contract 0.2.1, "Freshness" and "Locations vs reports"; review on #149 |
| `locations` by state at the end of the period, `reports` by `observed_at`; `invalid` records left out | Decided | Contract, "Locations vs reports"; #196 |
| `503` codes `READ_MODEL_NOT_READY` (before the first poll) and `AUTH_UNAVAILABLE` (no key) | Decided | Contract 0.2.1, `ServiceUnavailable` |
| DWMS contract rules: `obj3` tag, `x-tenant-scoped`, `x-audit-required`, `x-rate-limit` (60/min, `areas` 30/min) | Decided | Class 03 rules 2–3; contract 0.3.0 |
| One error shape, `ErrorEnvelope`, wrapped in `error` like the gateway (#98) and Feature 17 (#264), with `request_id` | Decided | Class 03 rule 4; contract 0.3.0 |
| `X-Request-Id` kept from the gateway or created as a ULID; errors never cached (`no-store`) | Decided | Class 03 (headers, caching); contract 0.3.0 |
| `Vary: Authorization` on cached answers | Decided | Class 03 (caching); contract 0.3.0 |
| Path prefix `/api/v1/analytics` (the slides show `/v1/api/...`) | **Open**; kept, as Feature 47 (#198) and the gateway auth routes use it | Class 03 rule 3 |
| Error code style: `UPPER_SNAKE` here, `snake_case` in the gateway and Feature 17 | **Open** | Class 03 rule 4; #98, #264 |
| Heatmap weight defined once, by Feature 47, from `by_bucket` | Decided | `docs/api/analytics-export.yaml` (#198); review on #149 |
| `bbox` optional (district extent by default); `TOO_MANY_CELLS` gives a `suggested_precision` | Decided | Contract, `/volume/areas`; review on #149 |
| Geohash cells for areas (precision 4–7, at most 5000 cells) | Decided | Contract, `/volume/areas` |
| Limits: 366 days, 400 intervals | Decided | Contract, `To` parameter and `/volume/timeseries` |
| `/healthz` answers `503` (`SERVICE_DEGRADED`) above 15 minutes of lag | Decided | Contract, `/healthz`; `app/health.py` |
| `unknown` bucket for no change in 7 days | Decided | README palette ("Unknown / stale"); contract |
| Locations per bucket over time (not only reports) | **Open**, later version | Review on #149 |
| How the poller logs in (`service` role, client credentials) | **Open**; `admin` token meanwhile | #250 |
| Role names allowed to read analytics (`supervisor`, `admin`) | **Open**; a setting meanwhile | #172, #197 |
