"""Cognito JWT verification.

The JWT **authenticates**; it does not authorise. This module answers exactly
one question — "is this token genuinely from our user pool, unexpired, and
issued to our client?" — and returns the subject. Roles, tenant, and grants are
resolved from the database afterwards (see `app/api/deps.py`), because a token
minted before a permission was revoked must not still carry that permission.

Every claim is verified. Nothing is trusted because it looks plausible.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx
import jwt
from jwt.algorithms import RSAAlgorithm

from app.core.config import Settings
from app.core.exceptions import AuthenticationError
from app.core.logging import get_logger

logger = get_logger(__name__)

#: The only algorithm we accept. Pinned rather than read from the token header:
#: honouring the header's `alg` is the classic `alg=none` and HS256-confusion
#: bypass, where an attacker signs with the public key as an HMAC secret.
ALLOWED_ALGORITHM = "RS256"

#: Cognito access tokens carry this; ID tokens say "id". Accepting an ID token
#: where an access token is expected is a real privilege confusion — they have
#: different audiences and lifetimes.
EXPECTED_TOKEN_USE = "access"  # noqa: S105 - a claim value, not a credential


@dataclass(frozen=True, slots=True)
class VerifiedToken:
    """A token that has passed every check. Still not an authorisation."""

    subject: str
    client_id: str
    groups: tuple[str, ...]
    username: str | None
    expires_at: datetime
    jti: str | None


class JWKSCache:
    """Fetches and caches the pool's public signing keys.

    Cognito rotates keys, so an unknown `kid` triggers a refetch — but that
    refetch is rate-limited, because otherwise a stream of tokens carrying
    random `kid` values turns this service into an amplifier pointed at the
    JWKS endpoint.
    """

    def __init__(self, settings: Settings, http_client: httpx.AsyncClient) -> None:
        self._uri = settings.cognito_jwks_uri
        self._client = http_client
        self._cache_seconds = settings.jwks_cache_seconds
        self._min_refetch_seconds = settings.jwks_min_refetch_seconds
        self._keys: dict[str, Any] = {}
        self._fetched_at: float = 0.0

    @property
    def _is_stale(self) -> bool:
        return (time.monotonic() - self._fetched_at) > self._cache_seconds

    async def get_signing_key(self, kid: str) -> Any:
        if not self._uri:
            raise AuthenticationError("authentication is not configured")

        if kid in self._keys and not self._is_stale:
            return self._keys[kid]

        since_last = time.monotonic() - self._fetched_at
        if kid not in self._keys and since_last < self._min_refetch_seconds:
            # Refused deliberately: an unknown kid this soon after a successful
            # fetch is far more likely to be an attacker probing than a real
            # rotation, and refetching on demand would be the amplification.
            raise AuthenticationError("unknown signing key", kid=kid)

        await self._refresh()

        key = self._keys.get(kid)
        if key is None:
            raise AuthenticationError("unknown signing key", kid=kid)
        return key

    async def _refresh(self) -> None:
        assert self._uri is not None
        try:
            response = await self._client.get(self._uri, timeout=10.0)
            response.raise_for_status()
            document = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise AuthenticationError(f"could not fetch JWKS: {exc}") from exc

        keys: dict[str, Any] = {}
        for entry in document.get("keys", []):
            kid = entry.get("kid")
            # Ignore any non-RSA key material rather than letting it near the
            # verifier: we only ever accept RS256.
            if not kid or entry.get("kty") != "RSA":
                continue
            try:
                keys[kid] = RSAAlgorithm.from_jwk(json.dumps(entry))
            except Exception:
                logger.warning("jwks_key_unparseable", kid=kid)

        if not keys:
            raise AuthenticationError("JWKS contained no usable RSA keys")

        self._keys = keys
        self._fetched_at = time.monotonic()
        logger.info("jwks_refreshed", key_count=len(keys))


class TokenVerifier:
    def __init__(self, settings: Settings, jwks: JWKSCache) -> None:
        self._settings = settings
        self._jwks = jwks

    async def verify(self, token: str) -> VerifiedToken:
        """Verify a Cognito access token, or raise `AuthenticationError`.

        The raised message is for logs. Callers must return a generic 401 to
        the client: telling an attacker *which* check failed is free tuning.
        """
        settings = self._settings
        issuer = settings.cognito_issuer
        expected_client = settings.cognito_client_id
        if not issuer or not expected_client:
            raise AuthenticationError("authentication is not configured")

        # Read the header only to route to the right key. Nothing here is
        # trusted; the signature check below is what makes any of it real.
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as exc:
            raise AuthenticationError(f"malformed token header: {exc}") from exc

        algorithm = header.get("alg")
        if algorithm != ALLOWED_ALGORITHM:
            # Catches alg=none and HS256 confusion before a key is even looked
            # up. `jwt.decode` would also reject it; this is the belt.
            raise AuthenticationError("unexpected token algorithm", algorithm=str(algorithm))

        kid = header.get("kid")
        if not kid:
            raise AuthenticationError("token header has no kid")

        key = await self._jwks.get_signing_key(kid)

        try:
            claims = jwt.decode(
                token,
                key=key,
                algorithms=[ALLOWED_ALGORITHM],
                issuer=issuer,
                leeway=settings.jwt_leeway_seconds,
                options={
                    "require": ["exp", "iat", "sub", "iss"],
                    "verify_signature": True,
                    "verify_exp": True,
                    "verify_iat": True,
                    "verify_iss": True,
                    # Cognito *access* tokens have no `aud`; the audience lives
                    # in `client_id`, checked explicitly below.
                    "verify_aud": False,
                },
            )
        except jwt.ExpiredSignatureError as exc:
            raise AuthenticationError("token expired") from exc
        except jwt.InvalidIssuerError as exc:
            raise AuthenticationError("token issuer mismatch") from exc
        except jwt.InvalidSignatureError as exc:
            raise AuthenticationError("token signature invalid") from exc
        except jwt.PyJWTError as exc:
            raise AuthenticationError(f"token rejected: {exc}") from exc

        token_use = claims.get("token_use")
        if token_use != EXPECTED_TOKEN_USE:
            raise AuthenticationError("wrong token type", token_use=str(token_use))

        client_id = claims.get("client_id")
        if client_id != expected_client:
            raise AuthenticationError("token audience mismatch")

        subject = claims.get("sub")
        if not subject:
            raise AuthenticationError("token has no subject")

        raw_groups = claims.get("cognito:groups") or []
        groups = tuple(str(g) for g in raw_groups) if isinstance(raw_groups, list) else ()

        return VerifiedToken(
            subject=str(subject),
            client_id=str(client_id),
            groups=groups,
            username=claims.get("username"),
            expires_at=datetime.fromtimestamp(float(claims["exp"]), tz=UTC),
            jti=claims.get("jti"),
        )
