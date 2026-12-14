from datetime import timedelta

import httpx
import pytest

from app.config import get_settings
from app.roles import ROLES
from lab.tokens import TokenSigner

SUMMARY = "/api/v1/analytics/volume/summary"
PERIOD = {"from": "2026-11-01T00:00:00Z", "to": "2026-12-01T00:00:00Z"}


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.anyio
async def test_missing_token_is_401(api: httpx.AsyncClient) -> None:
    response = await api.get(SUMMARY, params=PERIOD)
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert response.json()["error"]["code"] == "UNAUTHORIZED"


@pytest.mark.anyio
@pytest.mark.parametrize(
    "options",
    [
        {"issuer": "someone-else"},
        {"audience": "another-api"},
        {"lifetime": timedelta(minutes=-5)},  # expired beyond the 30 s tolerance
    ],
)
async def test_tokens_failing_a_check_are_401(
    api: httpx.AsyncClient, signer: TokenSigner, options: dict[str, object]
) -> None:
    token = signer.token("supervisor", "district-douala-01", **options)  # type: ignore[arg-type]
    response = await api.get(SUMMARY, params=PERIOD, headers=_bearer(token))
    assert response.status_code == 401


@pytest.mark.anyio
async def test_token_signed_by_another_key_is_401(api: httpx.AsyncClient) -> None:
    token = TokenSigner().token("supervisor", "district-douala-01")
    response = await api.get(SUMMARY, params=PERIOD, headers=_bearer(token))
    assert response.status_code == 401


def test_roles_are_the_adr_0001_enum() -> None:
    # #197: these five, exactly; "operator" is a persona of supervisor, "reporter" no role.
    assert {"citizen", "field_agent", "supervisor", "admin", "sensor"} == ROLES


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("role", "status"),
    [
        ("supervisor", 200),
        ("admin", 200),
        ("citizen", 403),
        ("field_agent", 403),
        ("sensor", 403),
    ],
)
async def test_every_adr_role_gets_its_answer(
    api: httpx.AsyncClient, signer: TokenSigner, role: str, status: int
) -> None:
    response = await api.get(
        SUMMARY, params=PERIOD, headers=_bearer(signer.token(role, "district-douala-01"))
    )
    assert response.status_code == status
    if status == 403:
        assert response.json()["error"]["code"] == "FORBIDDEN"


@pytest.mark.anyio
@pytest.mark.parametrize("role", ["operator", "reporter", "service", "Admin", "superuser"])
async def test_unknown_roles_are_rejected(
    api: httpx.AsyncClient, signer: TokenSigner, role: str
) -> None:
    response = await api.get(
        SUMMARY, params=PERIOD, headers=_bearer(signer.token(role, "district-douala-01"))
    )
    assert response.status_code == 403
    error = response.json()["error"]
    assert error["code"] == "FORBIDDEN"
    assert error["message"] == f"The role {role!r} is not a DWMS role."


@pytest.mark.anyio
async def test_empty_role_is_401(api: httpx.AsyncClient, signer: TokenSigner) -> None:
    response = await api.get(
        SUMMARY, params=PERIOD, headers=_bearer(signer.token("", "district-douala-01"))
    )
    assert response.status_code == 401


@pytest.mark.anyio
async def test_allowed_roles_follow_the_setting(
    api: httpx.AsyncClient, signer: TokenSigner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANALYTICS_ROLES", "admin")
    get_settings.cache_clear()
    admin = signer.token("admin", "district-douala-01")
    supervisor = signer.token("supervisor", "district-douala-01")
    assert (await api.get(SUMMARY, params=PERIOD, headers=_bearer(admin))).status_code == 200
    assert (await api.get(SUMMARY, params=PERIOD, headers=_bearer(supervisor))).status_code == 403


@pytest.mark.anyio
async def test_no_key_configured_is_503(
    api: httpx.AsyncClient, signer: TokenSigner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("AUTH_PUBLIC_KEY")
    get_settings.cache_clear()
    token = signer.token("supervisor", "district-douala-01")
    response = await api.get(SUMMARY, params=PERIOD, headers=_bearer(token))
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "AUTH_UNAVAILABLE"
