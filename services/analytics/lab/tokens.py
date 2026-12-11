# Test tokens shaped like Feature 12's (RS256, iss/aud, sub, role, tenant_id), for the lab
# and the unit tests only. Real tokens come from the gateway (PR #98).
from datetime import UTC, datetime, timedelta

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa


class TokenSigner:
    def __init__(self) -> None:
        self._key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.public_pem = (
            self._key.public_key()
            .public_bytes(
                serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
            )
            .decode()
        )

    def token(
        self,
        role: str,
        tenant_id: str,
        *,
        issuer: str = "dwms-auth-service",
        audience: str = "dwms-microservices",
        lifetime: timedelta = timedelta(hours=1),
    ) -> str:
        now = datetime.now(UTC)
        claims = {
            "sub": f"lab-{role}",
            "role": role,
            "tenant_id": tenant_id,
            "iss": issuer,
            "aud": audience,
            "iat": now,
            "exp": now + lifetime,
        }
        return jwt.encode(claims, self._key, algorithm="RS256")
