# The DWMS API contract rules (Class 03, "The DWMS API Contract Rules"), checked on our spec
# until the shared Spectral CI step exists.
import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from tests.conftest import CONTRACT

SPEC: dict[str, Any] = yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))
METHODS = {"get", "put", "post", "patch", "delete"}
OPERATIONS = [
    (f"{method.upper()} {path}", operation)
    for path, item in SPEC["paths"].items()
    for method, operation in item.items()
    if method in METHODS
]
NAMES = [name for name, _ in OPERATIONS]


def _resolve(node: dict[str, Any]) -> dict[str, Any]:
    while "$ref" in node:
        target: Any = SPEC
        for part in node["$ref"].removeprefix("#/").split("/"):
            target = target[part]
        node = target
    return node


@pytest.mark.parametrize(("name", "operation"), OPERATIONS, ids=NAMES)
def test_rule2_tagged_and_scoped(name: str, operation: dict[str, Any]) -> None:
    assert operation["tags"] == ["obj3"]
    assert isinstance(operation["x-audit-required"], bool)
    scoped = operation["x-tenant-scoped"]
    security = operation.get("security", SPEC["security"])
    # A tenant-scoped endpoint needs the token; only a public one may drop it.
    assert scoped is True if security else scoped is False
    if name.split()[1].startswith("/api/"):  # routed by the gateway
        limit = operation["x-rate-limit"]
        assert isinstance(limit, int) and limit > 0


@pytest.mark.parametrize(("name", "operation"), OPERATIONS, ids=NAMES)
def test_rule3_naming(name: str, operation: dict[str, Any]) -> None:
    assert re.fullmatch(r"[a-z]+(?:[A-Z][a-z0-9]*)*", operation["operationId"])
    assert re.fullmatch(r"(/[a-z0-9-]+|/\{[a-z_]+\})+", name.split()[1])


def test_operation_ids_are_unique() -> None:
    ids = [operation["operationId"] for _, operation in OPERATIONS]
    assert len(ids) == len(set(ids))


def test_rule3_schema_names_and_fields() -> None:
    for name, schema in SPEC["components"]["schemas"].items():
        assert re.fullmatch(r"(?:[A-Z][a-z0-9]*)+", name)
        for field in schema.get("properties", {}):
            assert re.fullmatch(r"[a-z][a-z0-9_]*", field), (name, field)


@pytest.mark.parametrize(("name", "operation"), OPERATIONS, ids=NAMES)
def test_rule4_every_error_uses_the_envelope(name: str, operation: dict[str, Any]) -> None:
    for status, response in operation["responses"].items():
        if status[0] in "45":
            for media in _resolve(response)["content"].values():
                assert media["schema"] == {"$ref": "#/components/schemas/ErrorEnvelope"}, status
                assert "X-Request-Id" in _resolve(response)["headers"], status


def test_every_code_the_service_sends_is_in_the_contract() -> None:
    error = SPEC["components"]["schemas"]["ErrorEnvelope"]["properties"]["error"]
    listed = set(error["properties"]["code"]["enum"])
    app = Path(__file__).resolve().parents[1] / "app"
    # The code argument of every ApiError(...), _bad(...) and error_response(...) call.
    call = re.compile(r"(?:ApiError|_bad|error_response)\((?:[^()\"]*?,)?\s*\"([A-Z][A-Z_]+)\"")
    sent = {code for source in app.glob("*.py") for code in call.findall(source.read_text("utf-8"))}
    assert sent == listed


def test_cacheable_answers_declare_cache_control_and_vary() -> None:
    for name, operation in OPERATIONS:
        if operation["x-tenant-scoped"]:
            headers = operation["responses"]["200"]["headers"]
            assert {"Cache-Control", "Vary", "X-Request-Id"} <= set(headers), name
