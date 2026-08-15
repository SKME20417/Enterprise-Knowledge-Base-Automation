"""Authentication and authorisation.

Tokens are signed with a locally generated RSA key and the JWKS endpoint is
faked, so these exercise the real verification path without ever contacting
Cognito.

Every rejection case here is permanent. A skipped auth test is an unlocked
door with a note on it saying the lock used to work.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Any

import httpx
import jwt
import pytest
import respx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.session import system_session
from tests.conftest import COGNITO_CLIENT_ID, COGNITO_ISSUER, COGNITO_JWKS_URI

KID = "test-key-1"
OTHER_KID = "rotated-key-2"


def _segment(raw: bytes) -> str:
    """Base64url without padding, as JWT requires."""
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _b64u(value: int) -> str:
    raw = value.to_bytes((value.bit_length() + 7) // 8, "big")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


class KeyPair:
    """An RSA key plus its JWKS representation."""

    def __init__(self, kid: str) -> None:
        self.kid = kid
        self.private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.private_pem = self.private.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )

    @property
    def public_pem(self) -> bytes:
        return self.private.public_key().public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )

    def jwk(self) -> dict[str, Any]:
        numbers = self.private.public_key().public_numbers()
        return {
            "kty": "RSA",
            "kid": self.kid,
            "use": "sig",
            "alg": "RS256",
            "n": _b64u(numbers.n),
            "e": _b64u(numbers.e),
        }

    def mint(self, **overrides: Any) -> str:
        now = int(time.time())
        claims: dict[str, Any] = {
            "sub": "sub-user-default",
            "iss": COGNITO_ISSUER,
            "client_id": COGNITO_CLIENT_ID,
            "token_use": "access",
            "iat": now,
            "exp": now + 3600,
            "jti": "jti-1",
            "username": "someone",
            "cognito:groups": ["ekba-user"],
        }
        claims.update(overrides)
        headers = {"kid": overrides.pop("_kid", self.kid)}
        return jwt.encode(claims, self.private_pem, algorithm="RS256", headers=headers)


@pytest.fixture(scope="session")
def keypair() -> KeyPair:
    return KeyPair(KID)


@pytest.fixture(scope="session")
def rotated_keypair() -> KeyPair:
    return KeyPair(OTHER_KID)


@pytest.fixture
def jwks_endpoint(keypair: KeyPair):  # type: ignore[no-untyped-def]
    """Serve our public key at the Cognito JWKS URL."""
    with respx.mock(assert_all_called=False) as mock:
        mock.get(COGNITO_JWKS_URI).mock(
            return_value=httpx.Response(200, json={"keys": [keypair.jwk()]})
        )
        yield mock


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _subject_for(factory: async_sessionmaker[AsyncSession], user_id: Any) -> str:
    async with system_session(factory) as session:
        return (
            await session.execute(
                text("SELECT cognito_sub FROM users WHERE id = :i"), {"i": user_id}
            )
        ).scalar_one()


class TestTokenRejection:
    """The exit criteria: every one of these must be refused."""

    async def test_no_token_is_401(self, client: AsyncClient) -> None:
        response = await client.get("/auth/me")
        assert response.status_code == 401
        assert response.headers.get("WWW-Authenticate", "").startswith("Bearer")

    async def test_garbage_token_is_401(self, client: AsyncClient) -> None:
        assert (await client.get("/auth/me", headers=auth("not.a.jwt"))).status_code == 401

    async def test_expired_token_is_rejected(
        self, client: AsyncClient, keypair: KeyPair, jwks_endpoint: Any
    ) -> None:
        now = int(time.time())
        token = keypair.mint(iat=now - 7200, exp=now - 3600)
        assert (await client.get("/auth/me", headers=auth(token))).status_code == 401

    async def test_wrong_issuer_is_rejected(
        self, client: AsyncClient, keypair: KeyPair, jwks_endpoint: Any
    ) -> None:
        token = keypair.mint(iss="https://cognito-idp.us-east-1.amazonaws.com/evil-pool")
        assert (await client.get("/auth/me", headers=auth(token))).status_code == 401

    async def test_wrong_audience_is_rejected(
        self, client: AsyncClient, keypair: KeyPair, jwks_endpoint: Any
    ) -> None:
        """A valid token for a *different* app client must not work here."""
        token = keypair.mint(client_id="some-other-app-client")
        assert (await client.get("/auth/me", headers=auth(token))).status_code == 401

    async def test_id_token_is_rejected_where_access_token_expected(
        self, client: AsyncClient, keypair: KeyPair, jwks_endpoint: Any
    ) -> None:
        """ID and access tokens have different audiences and lifetimes.

        Accepting one for the other is a genuine privilege confusion.
        """
        token = keypair.mint(token_use="id")
        assert (await client.get("/auth/me", headers=auth(token))).status_code == 401

    async def test_tampered_signature_is_rejected(
        self, client: AsyncClient, keypair: KeyPair, jwks_endpoint: Any
    ) -> None:
        token = keypair.mint()
        header, payload, signature = token.split(".")
        flipped = ("A" if signature[0] != "A" else "B") + signature[1:]
        assert (
            await client.get("/auth/me", headers=auth(f"{header}.{payload}.{flipped}"))
        ).status_code == 401

    async def test_tampered_payload_is_rejected(
        self, client: AsyncClient, keypair: KeyPair, jwks_endpoint: Any
    ) -> None:
        """Editing claims invalidates the signature — which is the point."""
        token = keypair.mint()
        header, _, signature = token.split(".")
        forged = (
            base64.urlsafe_b64encode(b'{"sub":"admin","token_use":"access"}').rstrip(b"=").decode()
        )
        assert (
            await client.get("/auth/me", headers=auth(f"{header}.{forged}.{signature}"))
        ).status_code == 401

    async def test_alg_none_is_rejected(
        self, client: AsyncClient, keypair: KeyPair, jwks_endpoint: Any
    ) -> None:
        """The classic bypass: an unsigned token claiming it needs no signature."""
        header = (
            base64.urlsafe_b64encode(b'{"alg":"none","kid":"test-key-1"}').rstrip(b"=").decode()
        )
        now = int(time.time())
        payload = (
            base64.urlsafe_b64encode(
                f'{{"sub":"attacker","iss":"{COGNITO_ISSUER}","client_id":"{COGNITO_CLIENT_ID}",'
                f'"token_use":"access","exp":{now + 3600},"iat":{now}}}'.encode()
            )
            .rstrip(b"=")
            .decode()
        )
        assert (
            await client.get("/auth/me", headers=auth(f"{header}.{payload}."))
        ).status_code == 401

    async def test_hmac_signed_token_is_rejected(
        self, client: AsyncClient, keypair: KeyPair, jwks_endpoint: Any
    ) -> None:
        """Algorithm confusion: sign with HS256 using the public key as secret.

        Works against any verifier that reads `alg` from the token instead of
        pinning it.
        """
        # Hand-crafted: PyJWT refuses to sign HS256 with a PEM key, which is a
        # sensible guard on its part — but an attacker is not using PyJWT.
        now = int(time.time())
        header = _segment(b'{"alg":"HS256","kid":"' + KID.encode() + b'"}')
        payload = _segment(
            json.dumps(
                {
                    "sub": "attacker",
                    "iss": COGNITO_ISSUER,
                    "client_id": COGNITO_CLIENT_ID,
                    "token_use": "access",
                    "iat": now,
                    "exp": now + 3600,
                }
            ).encode()
        )
        signing_input = f"{header}.{payload}".encode()
        signature = (
            base64.urlsafe_b64encode(
                hmac.new(keypair.public_pem, signing_input, hashlib.sha256).digest()
            )
            .rstrip(b"=")
            .decode()
        )

        assert (
            await client.get("/auth/me", headers=auth(f"{header}.{payload}.{signature}"))
        ).status_code == 401

    async def test_token_signed_by_an_unknown_key_is_rejected(
        self, client: AsyncClient, rotated_keypair: KeyPair, jwks_endpoint: Any
    ) -> None:
        """Correctly formed, correct claims, wrong signer."""
        token = rotated_keypair.mint()
        assert (await client.get("/auth/me", headers=auth(token))).status_code == 401

    async def test_valid_token_for_unknown_subject_is_rejected(
        self, client: AsyncClient, keypair: KeyPair, jwks_endpoint: Any
    ) -> None:
        """Genuine signature, no user row: deactivated, deleted, or never
        provisioned. The token is real and still worthless."""
        token = keypair.mint(sub="sub-that-does-not-exist")
        assert (await client.get("/auth/me", headers=auth(token))).status_code == 401

    async def test_failures_do_not_disclose_which_check_failed(
        self, client: AsyncClient, keypair: KeyPair, jwks_endpoint: Any
    ) -> None:
        """Distinct causes must produce the same client-facing message.

        Which check failed is free tuning for an attacker.
        """
        now = int(time.time())
        bodies = {
            (await client.get("/auth/me", headers=auth(keypair.mint(iat=now - 2, exp=now - 1))))
            .json()
            .get("error"),
            (await client.get("/auth/me", headers=auth(keypair.mint(client_id="wrong"))))
            .json()
            .get("error"),
            (await client.get("/auth/me", headers=auth(keypair.mint(iss="https://evil"))))
            .json()
            .get("error"),
        }
        assert len(bodies) == 1, f"error text varies by failure cause: {bodies}"


class TestSuccessfulAuthentication:
    async def test_valid_token_resolves_identity_from_the_database(
        self,
        client: AsyncClient,
        keypair: KeyPair,
        jwks_endpoint: Any,
        seeded: dict,
        session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        a = seeded["a"]
        subject = await _subject_for(session_factory, a["member_id"])

        response = await client.get("/auth/me", headers=auth(keypair.mint(sub=subject)))
        assert response.status_code == 200

        body = response.json()
        assert body["user_id"] == str(a["member_id"])
        assert body["tenant_id"] == str(a["tenant_id"])
        assert body["role"] == "user"
        # Grants come from the database, not the token.
        assert body["department_ids"] == [str(a["hr"])]

    async def test_token_claims_cannot_grant_departments(
        self,
        client: AsyncClient,
        keypair: KeyPair,
        jwks_endpoint: Any,
        seeded: dict,
        session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        """A forged-looking claim buys nothing, because nothing reads it.

        The token is genuinely signed; it simply asserts departments it has no
        authority to assert.
        """
        a = seeded["a"]
        subject = await _subject_for(session_factory, a["member_id"])
        token = keypair.mint(
            sub=subject,
            **{
                "custom:department_ids": [str(a["finance"])],
                "tenant_id": "00000000-0000-0000-0000-000000000000",
            },
        )
        body = (await client.get("/auth/me", headers=auth(token))).json()

        assert body["department_ids"] == [str(a["hr"])]
        assert body["tenant_id"] == str(a["tenant_id"])

    async def test_cognito_group_cannot_escalate_role(
        self,
        client: AsyncClient,
        keypair: KeyPair,
        jwks_endpoint: Any,
        seeded: dict,
        session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        """The database row is authoritative.

        A token carrying `ekba-admin` for a user stored as `user` is drift, and
        the safe reading is the stored one — a token issued before a demotion
        still carries the old group.
        """
        a = seeded["a"]
        subject = await _subject_for(session_factory, a["member_id"])
        token = keypair.mint(sub=subject, **{"cognito:groups": ["ekba-admin"]})

        assert (await client.get("/auth/me", headers=auth(token))).json()["role"] == "user"
        assert (await client.get("/auth/admin-check", headers=auth(token))).status_code == 403


class TestRoleEnforcement:
    async def test_admin_passes_admin_only_route(
        self,
        client: AsyncClient,
        keypair: KeyPair,
        jwks_endpoint: Any,
        seeded: dict,
        session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        a = seeded["a"]
        subject = await _subject_for(session_factory, a["admin_id"])
        response = await client.get("/auth/admin-check", headers=auth(keypair.mint(sub=subject)))
        assert response.status_code == 200
        assert response.json()["role"] == "admin"

    async def test_plain_user_is_refused(
        self,
        client: AsyncClient,
        keypair: KeyPair,
        jwks_endpoint: Any,
        seeded: dict,
        session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        a = seeded["a"]
        subject = await _subject_for(session_factory, a["member_id"])
        assert (
            await client.get("/auth/admin-check", headers=auth(keypair.mint(sub=subject)))
        ).status_code == 403


class TestGrantRevocation:
    async def test_revoking_a_grant_takes_effect_on_the_next_request(
        self,
        client: AsyncClient,
        keypair: KeyPair,
        jwks_endpoint: Any,
        seeded: dict,
        session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        """The whole reason grants are read live rather than from the token.

        The same unexpired token must stop conferring access the moment the
        grant is removed.
        """
        a = seeded["a"]
        subject = await _subject_for(session_factory, a["member_id"])
        token = keypair.mint(sub=subject)

        before = (await client.get("/auth/me", headers=auth(token))).json()
        assert before["department_ids"] == [str(a["hr"])]

        async with system_session(session_factory) as session, session.begin():
            await session.execute(
                text("DELETE FROM user_departments WHERE user_id = :u"), {"u": a["member_id"]}
            )

        after = (await client.get("/auth/me", headers=auth(token))).json()
        assert after["department_ids"] == []

    async def test_deactivated_user_is_locked_out_with_a_live_token(
        self,
        client: AsyncClient,
        keypair: KeyPair,
        jwks_endpoint: Any,
        seeded: dict,
        session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        a = seeded["a"]
        subject = await _subject_for(session_factory, a["member_id"])
        token = keypair.mint(sub=subject)
        assert (await client.get("/auth/me", headers=auth(token))).status_code == 200

        async with system_session(session_factory) as session, session.begin():
            await session.execute(
                text("UPDATE users SET is_active = false WHERE id = :u"), {"u": a["member_id"]}
            )

        assert (await client.get("/auth/me", headers=auth(token))).status_code == 401


class TestJWKSHandling:
    async def test_jwks_is_cached_not_refetched_per_request(
        self,
        client: AsyncClient,
        keypair: KeyPair,
        seeded: dict,
        session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        """One fetch should serve many requests.

        Refetching per request would make every API call depend on Cognito's
        availability and latency.
        """
        a = seeded["a"]
        subject = await _subject_for(session_factory, a["member_id"])

        with respx.mock(assert_all_called=False) as mock:
            route = mock.get(COGNITO_JWKS_URI).mock(
                return_value=httpx.Response(200, json={"keys": [keypair.jwk()]})
            )
            for _ in range(4):
                assert (
                    await client.get("/auth/me", headers=auth(keypair.mint(sub=subject)))
                ).status_code == 200

        assert route.call_count == 1

    async def test_unknown_kid_refetch_is_rate_limited(
        self, client: AsyncClient, rotated_keypair: KeyPair, keypair: KeyPair
    ) -> None:
        """An unknown `kid` triggers at most one refetch in the window.

        Otherwise a stream of tokens carrying random kids turns this service
        into an amplifier pointed at the JWKS endpoint.
        """
        with respx.mock(assert_all_called=False) as mock:
            route = mock.get(COGNITO_JWKS_URI).mock(
                return_value=httpx.Response(200, json={"keys": [keypair.jwk()]})
            )
            for _ in range(6):
                assert (
                    await client.get("/auth/me", headers=auth(rotated_keypair.mint()))
                ).status_code == 401

        assert route.call_count <= 2, f"JWKS refetched {route.call_count} times"

    async def test_jwks_outage_denies_rather_than_admits(
        self, client: AsyncClient, keypair: KeyPair
    ) -> None:
        """Fail closed. An auth check that cannot run is not an auth check
        that passed."""
        with respx.mock(assert_all_called=False) as mock:
            mock.get(COGNITO_JWKS_URI).mock(return_value=httpx.Response(503))
            assert (await client.get("/auth/me", headers=auth(keypair.mint()))).status_code == 401
