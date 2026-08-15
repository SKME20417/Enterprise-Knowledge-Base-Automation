"""End-to-end through the real ASGI stack, exercising every middleware."""

from __future__ import annotations

import uuid

import httpx
import respx
from httpx import AsyncClient

BASE = "https://gateway.test/api/v1/euri"


class TestLiveness:
    async def test_returns_200_without_touching_dependencies(self, client: AsyncClient) -> None:
        """Liveness must not depend on the gateway.

        If it did, a gateway outage would restart every container — turning a
        degraded service into no service at all.
        """
        response = await client.get("/health/live")
        assert response.status_code == 200
        assert response.json() == {"status": "alive"}


class TestReadiness:
    @respx.mock
    async def test_ready_when_gateway_is_healthy(self, client: AsyncClient) -> None:
        respx.get(f"{BASE}/models").mock(
            return_value=httpx.Response(200, json={"object": "list", "data": []})
        )
        response = await client.get("/health/ready")
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "ready"

        # Keyed by name rather than position: readiness gains dependencies as
        # phases land, and an index-based assertion breaks on every addition
        # without saying anything useful.
        states = {check["name"]: check["state"] for check in body["checks"]}
        assert states["euri_gateway"] == "healthy"
        assert states["postgres"] == "healthy"

    @respx.mock
    async def test_503_when_gateway_is_down(self, client: AsyncClient) -> None:
        respx.get(f"{BASE}/models").mock(return_value=httpx.Response(500, json={}))
        response = await client.get("/health/ready")
        assert response.status_code == 503
        assert response.json()["status"] == "not_ready"

    @respx.mock
    async def test_failure_detail_leaks_nothing_sensitive(self, client: AsyncClient) -> None:
        respx.get(f"{BASE}/models").mock(
            return_value=httpx.Response(
                401, json={"error": {"message": "Invalid or inactive API key"}}
            )
        )
        body = (await client.get("/health/ready")).json()
        raw = str(body)
        assert "euri-test-key-not-real" not in raw
        assert "gateway.test" not in raw


class TestCorrelationId:
    async def test_every_response_carries_an_id(self, client: AsyncClient) -> None:
        response = await client.get("/health/live")
        assert uuid.UUID(response.headers["X-Correlation-ID"])

    async def test_client_supplied_valid_uuid_is_preserved(self, client: AsyncClient) -> None:
        supplied = str(uuid.uuid4())
        response = await client.get("/health/live", headers={"X-Correlation-ID": supplied})
        assert response.headers["X-Correlation-ID"] == supplied

    async def test_malformed_id_is_replaced_not_echoed(self, client: AsyncClient) -> None:
        """An unvalidated echo is header injection and log forging."""
        hostile = "not-a-uuid\r\nX-Injected: evil"
        response = await client.get("/health/live", headers={"X-Correlation-ID": hostile})
        returned = response.headers["X-Correlation-ID"]
        assert returned != hostile
        assert uuid.UUID(returned)
        assert "X-Injected" not in response.headers

    async def test_ids_are_unique_per_request(self, client: AsyncClient) -> None:
        first = (await client.get("/health/live")).headers["X-Correlation-ID"]
        second = (await client.get("/health/live")).headers["X-Correlation-ID"]
        assert first != second


class TestSecurityHeaders:
    async def test_required_headers_present(self, client: AsyncClient) -> None:
        headers = (await client.get("/health/live")).headers
        assert headers["X-Content-Type-Options"] == "nosniff"
        assert headers["X-Frame-Options"] == "DENY"
        assert headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
        assert "geolocation=()" in headers["Permissions-Policy"]

    async def test_csp_is_self_only(self, client: AsyncClient) -> None:
        """Self-only CSP is why fonts must stay self-hosted."""
        csp = (await client.get("/health/live")).headers["Content-Security-Policy"]
        assert "default-src 'self'" in csp
        assert "frame-ancestors 'none'" in csp

    async def test_no_hsts_in_development(self, client: AsyncClient) -> None:
        """HSTS on plain-HTTP localhost poisons the browser's HSTS cache."""
        headers = (await client.get("/health/live")).headers
        assert "Strict-Transport-Security" not in headers


class TestTrustedHost:
    async def test_unknown_host_is_rejected(self, client: AsyncClient) -> None:
        response = await client.get("/health/live", headers={"Host": "evil.example"})
        assert response.status_code == 400


class TestErrorHandling:
    async def test_unknown_route_returns_404_with_no_internals(self, client: AsyncClient) -> None:
        response = await client.get("/definitely/not/a/route")
        assert response.status_code == 404
        assert "Traceback" not in response.text
