"""The collectors split long windows and follow pages to the end (#36).

Each collector runs against the simulator app through a transport that
forwards every request to it, so the simulator's 400 on an oversized window
and its page tokens are the real constraint, not a stub's. Collectors ask for
the width's maximum page size, so a chunk normally takes one request; the
`page_size` argument makes the provider return smaller pages than asked, to
prove the collectors follow every page.

The simulator runs its clean baseline, with no scenarios. Its data is random,
so a weekend day can have no usage at all: coverage is checked on the
request windows, not on which days happen to have rows.
"""

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from monitor.collectors.anthropic import AnthropicUsageSource
from monitor.collectors.openai import OpenAIUsageSource
from monitor.simulator.app import create_app

START = datetime(2026, 10, 1, tzinfo=UTC)


@pytest.fixture(scope="module")
def sim() -> TestClient:
    return TestClient(create_app(scenarios=[]))


def forwarding(
    sim: TestClient, seen: list[httpx.Request], page_size: int | None = None
) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        params = list(request.url.params.multi_items())
        if page_size is not None:
            params = [(k, v) for k, v in params if k != "limit"] + [("limit", str(page_size))]
        resp = sim.request(
            request.method, request.url.path, params=params, headers=dict(request.headers)
        )
        return httpx.Response(resp.status_code, json=resp.json(), request=request)

    return httpx.MockTransport(handler)


def anthropic(
    sim: TestClient, seen: list[httpx.Request], page_size: int | None = None
) -> AnthropicUsageSource:
    transport = forwarding(sim, seen, page_size)
    return AnthropicUsageSource("http://sim/anthropic", "k", transport=transport)


def openai(
    sim: TestClient, seen: list[httpx.Request], page_size: int | None = None
) -> OpenAIUsageSource:
    transport = forwarding(sim, seen, page_size)
    return OpenAIUsageSource("http://sim/openai", "k", transport=transport)


def iso(t: datetime) -> str:
    return t.isoformat().replace("+00:00", "Z")


def window(request: httpx.Request) -> tuple[datetime, datetime]:
    """The time window one usage request asked for, from either provider."""
    params = request.url.params
    if "starting_at" in params:
        return (
            datetime.fromisoformat(params["starting_at"].replace("Z", "+00:00")),
            datetime.fromisoformat(params["ending_at"].replace("Z", "+00:00")),
        )
    return (
        datetime.fromtimestamp(int(params["start_time"]), tz=UTC),
        datetime.fromtimestamp(int(params["end_time"]), tz=UTC),
    )


SOURCES = [pytest.param(anthropic, id="anthropic"), pytest.param(openai, id="openai")]


@pytest.mark.parametrize("make", SOURCES)
def test_ten_days_of_hourly_usage_is_chunked_at_7_days(sim: TestClient, make) -> None:
    seen: list[httpx.Request] = []
    rows, _ = make(sim, seen).fetch_usage((iso(START), iso(START + timedelta(days=10))), "1h")

    # A 7-day chunk of 168 buckets, then a 3-day chunk, with no gap between.
    assert [window(r) for r in seen] == [
        (START, START + timedelta(days=7)),
        (START + timedelta(days=7), START + timedelta(days=10)),
    ]
    keys = [(r["bucket_start"], r["scope_id"], r["api_key_id"], r["model"]) for r in rows]
    assert len(keys) == len(set(keys))


@pytest.mark.parametrize("make", SOURCES)
def test_two_days_of_minute_usage_is_chunked_at_24_hours(sim: TestClient, make) -> None:
    seen: list[httpx.Request] = []
    make(sim, seen).fetch_usage((iso(START), iso(START + timedelta(days=2))), "1m")
    # Two 1440-bucket chunks.
    assert len(seen) == 2


@pytest.mark.parametrize("make", SOURCES)
def test_forty_days_of_daily_usage_is_chunked_at_31_days(sim: TestClient, make) -> None:
    seen: list[httpx.Request] = []
    make(sim, seen).fetch_usage((iso(START), iso(START + timedelta(days=40))), "1d")
    # Chunks of 31 and 9 days.
    assert len(seen) == 2


def test_anthropic_costs_cover_a_forty_day_window(sim: TestClient) -> None:
    seen: list[httpx.Request] = []
    rows, _ = anthropic(sim, seen).fetch_costs((iso(START), iso(START + timedelta(days=40))))
    # Chunks of 31 and 9 days, with no gap between them.
    windows = [(r.url.params["starting_at"], r.url.params["ending_at"]) for r in seen]
    assert windows == [
        ("2026-10-01T00:00:00Z", "2026-11-01T00:00:00Z"),
        ("2026-11-01T00:00:00Z", "2026-11-10T00:00:00Z"),
    ]
    assert {row["day"][:7] for row in rows} == {"2026-10", "2026-11"}


def test_anthropic_requests_group_by_workspace(sim: TestClient) -> None:
    """The API returns a null workspace_id unless it is asked to group by it (#44)."""
    seen: list[httpx.Request] = []
    window = (iso(START), iso(START + timedelta(days=1)))
    anthropic(sim, seen).fetch_usage(window, "1h")
    anthropic(sim, seen).fetch_costs(window)

    groups = [request.url.params.get_list("group_by") for request in seen]
    assert groups == [["workspace_id", "api_key_id", "model"], ["workspace_id", "description"]]


def test_openai_costs_cover_a_ten_day_window(sim: TestClient) -> None:
    seen: list[httpx.Request] = []
    rows, _ = openai(sim, seen).fetch_costs((iso(START), iso(START + timedelta(days=10))))
    (request,) = seen
    assert request.url.params["start_time"] == str(int(START.timestamp()))
    assert request.url.params["end_time"] == str(int((START + timedelta(days=10)).timestamp()))
    assert rows


def test_anthropic_sends_one_request_per_page(sim: TestClient) -> None:
    seen: list[httpx.Request] = []
    anthropic(sim, seen).fetch_usage((iso(START), iso(START + timedelta(hours=24))), "1h")
    assert len(seen) == 1


@pytest.mark.parametrize("make", SOURCES)
def test_usage_pages_are_followed_to_the_end(sim: TestClient, make) -> None:
    seen: list[httpx.Request] = []
    span = (iso(START), iso(START + timedelta(days=10)))
    rows, _ = make(sim, seen, page_size=24).fetch_usage(span, "1h")
    unpaged, _ = make(sim, []).fetch_usage(span, "1h")

    # Chunks of 168 and 72 buckets, served 24 at a time: 7 pages, then 3.
    # Following every page gives the same rows as one page per chunk.
    assert len(seen) == 10
    assert rows and rows == unpaged


def test_cost_pages_are_followed_to_the_end(sim: TestClient) -> None:
    seen: list[httpx.Request] = []
    window = (iso(START), iso(START + timedelta(days=10)))
    rows, _ = openai(sim, seen, page_size=7).fetch_costs(window)
    unpaged, _ = openai(sim, []).fetch_costs(window)
    assert len(seen) == 2
    assert rows and rows == unpaged


@pytest.mark.parametrize("make", SOURCES)
def test_every_page_is_kept_for_raw_payload_storage(sim: TestClient, make) -> None:
    seen: list[httpx.Request] = []
    source = make(sim, seen, page_size=24)
    source.fetch_usage((iso(START), iso(START + timedelta(days=2))), "1h")
    assert len(source.raw_pages) == 2
    assert all("data" in page.body for page in source.raw_pages)
    assert source.raw_pages[1].params["page"]
