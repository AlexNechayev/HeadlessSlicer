import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from headlessslicer import __version__


@pytest.mark.anyio
async def test_health_reports_ok_with_database(client: AsyncClient) -> None:
    response = await client.get("/api/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "version": __version__,
        "database": {"reachable": True, "schema_version": 2},
    }


@pytest.mark.anyio
async def test_health_is_degraded_when_database_is_unreachable(
    app: FastAPI, client: AsyncClient
) -> None:
    await app.state.db.close()

    response = await client.get("/api/health")

    assert response.status_code == 503
    assert response.json() == {
        "status": "degraded",
        "version": __version__,
        "database": {"reachable": False, "schema_version": None},
    }


@pytest.mark.anyio
async def test_responses_carry_a_request_id(client: AsyncClient) -> None:
    generated = await client.get("/api/health")
    echoed = await client.get("/api/health", headers={"X-Request-ID": "abc-123"})

    assert len(generated.headers["x-request-id"]) == 32
    assert echoed.headers["x-request-id"] == "abc-123"
