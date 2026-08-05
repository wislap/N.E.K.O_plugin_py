import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


pytestmark = pytest.mark.asyncio


async def test_request_id_header_is_generated(client: AsyncClient):
    response = await client.get("/health")

    assert response.status_code == 200
    assert response.headers["X-Request-ID"].startswith("req-")


async def test_readiness_reports_database_and_migration_state(client: AsyncClient):
    response = await client.get("/ready")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    assert response.json() == {
        "status": "ready",
        "checks": {
            "database": "ok",
            "migrations": "ok",
            "writable": "ok",
        },
    }


async def test_readiness_rejects_an_outdated_database_migration(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await db_session.execute(
        text("UPDATE alembic_version SET version_num = 'outdated_revision'")
    )
    await db_session.commit()

    response = await client.get("/ready")

    assert response.status_code == 503
    assert response.headers["content-type"] == "application/json"
    assert response.json() == {
        "status": "not_ready",
        "checks": {
            "database": "ok",
            "migrations": "outdated",
            "writable": "unknown",
        },
    }


async def test_request_id_header_is_preserved(client: AsyncClient):
    response = await client.get(
        "/health",
        headers={"X-Request-ID": "web-test-request-123"},
    )

    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == "web-test-request-123"


async def test_invalid_request_id_header_is_replaced(client: AsyncClient):
    response = await client.get(
        "/health",
        headers={"X-Request-ID": "bad request id"},
    )

    assert response.status_code == 200
    assert response.headers["X-Request-ID"].startswith("req-")


async def test_request_id_header_is_added_to_error_responses(client: AsyncClient):
    response = await client.get(
        "/missing",
        headers={"X-Request-ID": "web-not-found-123"},
    )

    assert response.status_code == 404
    assert response.headers["X-Request-ID"] == "web-not-found-123"


async def test_private_submission_responses_are_never_cached(client: AsyncClient):
    private_response = await client.get("/api/v1/review/submissions/mine")
    public_response = await client.get("/health")

    assert private_response.status_code == 401
    assert private_response.headers["cache-control"] == "no-store"
    assert private_response.headers["pragma"] == "no-cache"
    assert "cache-control" not in public_response.headers


async def test_cors_exposes_request_id_header(client: AsyncClient):
    response = await client.get(
        "/health",
        headers={"Origin": "http://localhost:5173"},
    )

    assert response.status_code == 200
    assert "X-Request-ID" in response.headers["access-control-expose-headers"]


async def test_credentialed_cors_allows_loopback_but_rejects_unknown_origins(
    client: AsyncClient,
):
    preflight_headers = {
        "Access-Control-Request-Method": "GET",
        "Access-Control-Request-Headers": "Authorization",
    }
    attacker = await client.options(
        "/api/v1/plugins",
        headers={"Origin": "https://attacker.invalid", **preflight_headers},
    )
    loopback = await client.options(
        "/api/v1/plugins",
        headers={"Origin": "http://localhost:5173", **preflight_headers},
    )

    assert attacker.status_code == 400
    assert "access-control-allow-origin" not in attacker.headers
    assert loopback.status_code == 200
    assert loopback.headers["access-control-allow-origin"] == (
        "http://localhost:5173"
    )
    assert loopback.headers["access-control-allow-credentials"] == "true"
