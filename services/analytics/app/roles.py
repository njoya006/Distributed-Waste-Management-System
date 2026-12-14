# The JWT `role` values of ADR-0001, as decided in #197: "operator" is the persona
# label for `supervisor`, and "reporter" is not a role. Any other value is rejected.
ROLES = frozenset({"citizen", "field_agent", "supervisor", "admin", "sensor"})
