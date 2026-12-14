# Analytics Service (`services/analytics`)

Objective 3. **Feature 45 (Waste-volume analytics), IMP.** Claim: Discussion #148 ·
PR #149 into `feat/obj3/analytics-volume` · Contract: [`docs/api/analytics.yaml`](../../docs/api/analytics.yaml) (0.3.1).

Feature 47 (heatmap & PDF export) is built in the same service, with its own contract
(`docs/api/analytics-export.yaml`, PR #198).

**Reference:** [`docs/analytics/reference/volume.md`](../../docs/analytics/reference/volume.md),
published on the documentation site. It is the one place for what the service does: endpoints,
data model, configuration, errors, how to run and test it, and known limits. This README keeps
only what a developer of the service needs on top of it.

## Tech stack

Within the stack set by CONTRIBUTING.md; exact versions are pinned in `pyproject.toml`.

| Layer | Choice | Version |
|---|---|---|
| Language | Python | 3.11+ (Docker image `python:3.12.8-slim`) |
| Web framework | FastAPI on Uvicorn | 0.115.12 / 0.34.2 |
| Validation and settings | Pydantic v2, pydantic-settings | 2.11.4 / 2.9.1 |
| Database access | SQLAlchemy 2 with the psycopg 3 driver, GeoAlchemy2 | 2.0.41 / 3.2.9 / 0.17.1 |
| Schema migrations | Alembic | 1.15.2 |
| Database | PostgreSQL 16 + PostGIS 3.4+, own `analytics` schema | `analytics-db` in Compose (#97) |
| Token checks | PyJWT (RS256) | 2.10.1 |
| HTTP client (poller) | HTTPX | 0.28.1 |
| Tests | pytest, HTTPX (in-process ASGI client), openapi-schema-validator | 8.3.5 / 0.28.1 / 0.9.0 |
| Lint, format, types | Ruff, mypy (strict) | 0.11.8 / 1.15.0 |
| Packaging and running | Docker, Docker Compose v2 | Port `8006` |

## Status

| Part | State |
|---|---|
| API contract | Done: `docs/api/analytics.yaml` 0.3.1, following the DWMS contract rules of Class 03 |
| Implementation reference | Done: `docs/analytics/reference/volume.md`, from `docs/templates/imp-technical-doc.md`; `mkdocs build --strict` passes |
| Read model (`analytics` schema) and its migration | Done |
| Poller of Feature 18's `GET /reports?updated_since=…` (#196) | Done, tested against a local stand-in of Feature 18 (lecturer's advice in #111); a malformed item is skipped and logged |
| `summary`, `timeseries` and `areas` endpoints | Done |
| Token and role checks | Done: the ADR-0001 roles decided in #197; unknown roles are refused |
| Poller's own login (`service` role) | Waits for #250. An `admin` token is used meanwhile; it expires after 15 minutes |
| Compose blocks | In Feature 1's #97: `analytics`, `analytics-poller`, `analytics-db`. [`compose-service.yaml`](compose-service.yaml) holds the same two service blocks |
| Run against a live PostgreSQL and the real Feature 18 | Not yet (no Docker here); see the reference, "Limits and known gaps" |

## Quick start

```bash
python -m venv .venv
.venv/Scripts/pip install -e ".[dev]"      # Windows; use .venv/bin/ on Linux/macOS
.venv/Scripts/python -m lab.run            # local lab: Feature 18 stand-in, API, poller
```

The reference explains the lab and how to run with a database.

## Code layout

| Path | Contents |
|---|---|
| `app/main.py` | `create_app()`: builds the FastAPI app and includes each router |
| `app/config.py` | Settings read from environment variables |
| `app/roles.py` | The ADR-0001 role names (#197) |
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
python -m pytest -q          # 127 tests
ruff check . && ruff format --check .
mypy app tests lab           # strict
```

From the repository root, the reference page is checked with `mkdocs build --strict` (see
`docs/CONTRIBUTING-docs.md`).

## For the Feature 45 documenter

The tutorial and the ADR (`docs/obj3/analytics-adr`) belong to the Feature 45 DOC role. To
keep them aligned with the code:

- **Sources of truth.** Behaviour: [`docs/api/analytics.yaml`](../../docs/api/analytics.yaml).
  Everything else (running, configuration, errors, limits): the reference page,
  [`docs/analytics/reference/volume.md`](../../docs/analytics/reference/volume.md). If the docs
  and the code disagree, comment on PR #149 and the code or contract will be fixed, rather than
  documenting around it.
- **Same words everywhere.** *Amount bucket*, *read model*, *poller*, *`data_as_of`*,
  *location* (counted once, by its state at the end of the period) versus *report* (every
  submission), *geohash cell*, *district* (`tenant_id`).
- **Decisions for the ADR.** This table is updated in PR #149 whenever one changes.

| Decision | Status | Where it is discussed or defined |
|---|---|---|
| Own read model instead of reading the `locations` schema | Decided | CONTRIBUTING.md rule; contract, "Freshness" |
| Read model filled by polling `GET /reports?updated_since=…` (overlap 10 s, de-duplicate by `(id, version)`, read every page); events may replace it later | Decided | #196, #51 |
| A polled item that does not fit (bucket, coordinates, offset, length, missing field) is skipped and logged; the rest of the poll is saved | Decided | Review on #149 (Feature 47) |
| One poller process applies migrations; API containers only read | Decided | Reference, "Where it fits"; `compose-service.yaml` |
| Every version kept, so `as_of` can rebuild a past state | Decided | Contract, "Locations vs reports" |
| `data_as_of` = instant the read model is complete up to; answers never go past it; `as_of` pins one snapshot | Decided | Contract 0.2.1, "Freshness" and "Locations vs reports"; review on #149 |
| `locations` by state at the end of the period, `reports` by `observed_at`; `invalid` records left out | Decided | Contract, "Locations vs reports"; #196 |
| `503` codes `READ_MODEL_NOT_READY` (before the first poll) and `AUTH_UNAVAILABLE` (no key) | Decided | Contract 0.2.1, `ServiceUnavailable` |
| DWMS contract rules: `obj3` tag, `x-tenant-scoped`, `x-audit-required`, `x-rate-limit` (60/min, `areas` 30/min) | Decided | Class 03 rules 2–3; contract 0.3.0 |
| One error shape, `ErrorEnvelope`, wrapped in `error` like the gateway (#98) and Feature 17 (#264), with `request_id` | Decided | Class 03 rule 4; contract 0.3.0 |
| `X-Request-Id` kept from the gateway or created as a ULID; errors never cached (`no-store`) | Decided | Class 03 (headers, caching); contract 0.3.0 |
| `Vary: Authorization` on cached answers | Decided | Class 03 (caching); contract 0.3.0 |
| Roles: the ADR-0001 enum `citizen`, `field_agent`, `supervisor`, `admin`, `sensor`; `supervisor` and `admin` read analytics; any other role gets `403`; `ANALYTICS_ROLES` accepts only these names | Decided | Lecturer's decision on #197; contract 0.3.1 |
| Implementation reference published under `docs/analytics/reference/` | Decided | `docs/CONTRIBUTING-docs.md`; review on #149 |
| Path prefix `/api/v1/analytics` (the slides show `/v1/api/...`) | **Open**; kept until one prefix is chosen for every service | #293; Class 03 rule 3 |
| Error code style: `UPPER_SNAKE` here, `snake_case` in the gateway and Feature 17 | **Open** | Class 03 rule 4; #98, #264 |
| Heatmap weight defined once, by Feature 47, from `by_bucket` | Decided | `docs/api/analytics-export.yaml` (#198); review on #149 |
| `bbox` optional (district extent by default); `TOO_MANY_CELLS` gives a `suggested_precision` | Decided | Contract, `/volume/areas`; review on #149 |
| Geohash cells for areas (precision 4–7, at most 5000 cells) | Decided | Contract, `/volume/areas` |
| Limits: 366 days, 400 intervals | Decided | Contract, `To` parameter and `/volume/timeseries` |
| `/healthz` answers `503` (`SERVICE_DEGRADED`) above 15 minutes of lag | Decided | Contract, `/healthz`; `app/health.py` |
| `unknown` bucket for no change in 7 days | Decided | README palette ("Unknown / stale"); contract |
| Locations per bucket over time (not only reports) | **Open**, later version | Review on #149 |
| How the poller logs in (`service` role, client credentials); the interim `admin` token expires after 15 minutes | **Open** | #250; review on #149 |
