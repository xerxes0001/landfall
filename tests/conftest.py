from __future__ import annotations

import pytest

from landfall.github.client import GitHubClient
from landfall.store.cache import Cache
from tests.helpers import FakeClock


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def cache(tmp_path) -> Cache:
    return Cache(tmp_path / "cache.json")


@pytest.fixture
def client_factory(clock):
    def make(transport=None, cache=None, **kwargs) -> GitHubClient:
        return GitHubClient(
            "test-token",
            transport=transport,
            cache=cache,
            sleep=clock.sleep,
            now=clock.now,
            **kwargs,
        )

    return make
