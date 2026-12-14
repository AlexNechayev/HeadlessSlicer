import pytest
from httpx import AsyncClient


@pytest.mark.anyio
async def test_hello_returns_greeting(client: AsyncClient) -> None:
    response = await client.get("/api/hello")

    assert response.status_code == 200
    assert response.json() == {"message": "Hello from HeadlessSlicer"}
