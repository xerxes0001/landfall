from __future__ import annotations

import httpx
import pytest

from landfall.github.client import Pool, RepoNotFound, ServerError


def test_403_rate_limit_zero_sleeps_until_reset_then_retries(client_factory, clock):
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if len(requests) == 1:
            return httpx.Response(
                403,
                headers={
                    "X-RateLimit-Remaining": "0",
                    "X-RateLimit-Reset": str(int(clock.now()) + 2),
                },
                json={"message": "API rate limit exceeded"},
            )
        return httpx.Response(200, json={"ok": True})

    client = client_factory(transport=httpx.MockTransport(handler))

    assert client.get("/repos/o/r") == {"ok": True}
    assert len(requests) == 2
    assert sum(clock.sleeps) >= 2


def test_429_retry_after_sleeps_then_retries(client_factory, clock):
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if len(requests) == 1:
            return httpx.Response(429, headers={"Retry-After": "5"}, json={"message": "slow down"})
        return httpx.Response(200, json={"ok": True})

    client = client_factory(transport=httpx.MockTransport(handler))

    assert client.get("/repos/o/r") == {"ok": True}
    assert len(requests) == 2
    assert sum(clock.sleeps) >= 5


def test_500_three_times_raises_after_three_attempts_not_four(client_factory, clock):
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(500, json={"message": "boom"})

    client = client_factory(transport=httpx.MockTransport(handler))

    with pytest.raises(ServerError):
        client.get("/repos/o/r")

    assert len(requests) == 3


def test_404_raises_immediately_with_exactly_one_request(client_factory):
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(404, json={"message": "Not Found"})

    client = client_factory(transport=httpx.MockTransport(handler))

    with pytest.raises(RepoNotFound):
        client.get("/repos/o/r")

    assert len(requests) == 1


def test_etag_round_trip_returns_cached_body_at_zero_pool_cost(client_factory, clock, cache):
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if len(requests) == 1:
            return httpx.Response(200, headers={"ETag": '"abc"'}, json={"full_name": "o/r"})
        assert request.headers.get("If-None-Match") == '"abc"'
        return httpx.Response(304)

    client = client_factory(transport=httpx.MockTransport(handler), cache=cache)

    first = client.get("/repos/o/r", etag_ttl=3600)
    assert first == {"full_name": "o/r"}

    clock.advance(3601)
    second = client.get("/repos/o/r", etag_ttl=3600)

    assert second == first
    assert len(requests) == 2
    assert client.calls[Pool.CORE] == 1


def test_search_pool_never_exceeds_25_in_a_rolling_minute(client_factory, clock):
    times: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        times.append(clock.now())
        return httpx.Response(200, json={"total_count": 0, "items": [], "incomplete_results": False})

    client = client_factory(transport=httpx.MockTransport(handler))

    for _ in range(100):
        client.get_search("repo:o/r is:pr is:merged")

    assert len(times) == 100
    assert client.calls[Pool.SEARCH] == 100
    for start in times:
        in_window = sum(1 for moment in times if start <= moment < start + 60)
        assert in_window <= 25
