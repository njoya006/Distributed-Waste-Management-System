import re
import secrets
import time
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response

HEADER = "X-Request-Id"
# What the gateway sends (a ULID, at most 64 characters). Anything else is replaced, so a
# client-chosen value can never put odd characters into logs or error bodies.
_VALID = re.compile(r"[0-9A-Za-z._-]{1,64}")
_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def new_ulid() -> str:
    # 48-bit millisecond time + 80 random bits, Crockford base32: sorts by creation time.
    value = (time.time_ns() // 1_000_000) << 80 | secrets.randbits(80)
    return "".join(_CROCKFORD[(value >> shift) & 31] for shift in range(125, -1, -5))


def request_id_of(request: Request) -> str:
    request_id: str | None = getattr(request.state, "request_id", None)
    if request_id is None:
        incoming = request.headers.get(HEADER, "")
        request_id = incoming if _VALID.fullmatch(incoming) else new_ulid()
        request.state.request_id = request_id
    return request_id


def register_request_id(app: FastAPI) -> None:
    # The gateway sets X-Request-Id; it is echoed on every response and in every error body.
    @app.middleware("http")
    async def echo_request_id(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        request_id = request_id_of(request)
        response = await call_next(request)
        response.headers[HEADER] = request_id
        return response
