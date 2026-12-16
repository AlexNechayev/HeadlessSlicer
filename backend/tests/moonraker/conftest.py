from collections.abc import AsyncIterator

import pytest
from fake_moonraker import FakeMoonraker


@pytest.fixture
async def fake() -> AsyncIterator[FakeMoonraker]:
    """A fake Moonraker served on 127.0.0.1 for the duration of the test."""
    async with FakeMoonraker().serve() as server:
        yield server


@pytest.fixture
async def fake_with_key() -> AsyncIterator[FakeMoonraker]:
    async with FakeMoonraker(api_key="test-key").serve() as server:
        yield server
