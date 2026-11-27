"""Exercise the real Home Assistant loader, flows, services and Store."""

import asyncio
import json
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
import yaml
from custom_components.local_news_ai import rss
from custom_components.local_news_ai.articles import (
    Article,
    Feed,
    fingerprint,
    title_signature,
)
from custom_components.local_news_ai.const import (
    DEFAULTS,
    DOMAIN,
    EVENT_PUBLISHED,
    GEMINI_PLATFORM,
)
from custom_components.local_news_ai.gemini import AnalysisError, parse_reply
from homeassistant.components.conversation import agent_manager
from homeassistant.components.conversation import services as conversation_services
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import SupportsResponse
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.template import Template
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

AGENT = "conversation.news_gemini"
FEED = Feed("Źródło testowe", "https://example.com/rss")
RESULT = {
    "title": "W Mielcu zamknięto ulicę na czas remontu",
    "importance": 5,
    "region": "Mielec",
    "category": "komunikacja",
    "is_clickbait": True,
    "is_advertisement": False,
    "relevant": True,
}


def reply(result=RESULT):
    speech = result if isinstance(result, str) else json.dumps(result)
    return {"response": {"speech": {"plain": {"speech": speech}}}}


def news(index: int, *, age=1, dated=True, description=None) -> Article:
    now = datetime.now(UTC)
    item_id = fingerprint(str(index))
    title = f"Zobacz co stało się dzisiaj w Mielcu numer {index}"
    return Article(
        id=item_id,
        keys=(item_id,),
        signature=title_signature(title),
        published_at=(now - timedelta(hours=age)).isoformat() if dated else None,
        fetched_at=now.isoformat(),
        original_title=title,
        description=description
        if description is not None
        else ("W Mielcu rozpoczął się remont i wprowadzono objazd ulicą Wolności."),
        url=f"https://example.com/{index}",
        source=FEED.name,
        sources=(FEED.name,),
    )


def register_agent(hass, handler=None, features=0, state="ready"):
    entity = er.async_get(hass).async_get_or_create(
        "conversation",
        GEMINI_PLATFORM,
        "configured-elsewhere",
        suggested_object_id="news_gemini",
    )
    assert entity.entity_id == AGENT
    hass.states.async_set(AGENT, state, {"supported_features": features})
    if handler is not None:
        hass.services.async_register(
            "conversation",
            "process",
            handler,
            supports_response=SupportsResponse.ONLY,
        )


@pytest.fixture
def fetch():
    with patch.object(rss, "fetch_feed", new_callable=AsyncMock) as mocked:
        mocked.return_value = [news(1)]
        yield mocked


async def setup(hass, **settings):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            "agent": AGENT,
            "feeds": [asdict(FEED)],
            **settings,
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state == ConfigEntryState.LOADED
    return entry


async def action(hass, name, data=None):
    await hass.services.async_call(DOMAIN, name, data, blocking=True)
    await hass.async_block_till_done()


async def test_flows_and_entities(news_hass, fetch):
    hass = news_hass
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert flow["type"] == FlowResultType.FORM
    invalid = await hass.config_entries.flow.async_configure(
        flow["flow_id"],
        {
            "ai_enabled": True,
            "default_feeds": False,
            "feed_url": "file:///etc/passwd",
        },
    )
    assert invalid["errors"] == {"feed_url": "invalid_url"}
    created = await hass.config_entries.flow.async_configure(
        flow["flow_id"],
        {
            "ai_enabled": False,
            "default_feeds": False,
            "feed_url": "https://example.com/rss",
        },
    )
    assert created["type"] == FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    entry = created["result"]
    assert entry.state == ConfigEntryState.LOADED
    assert hass.states.get("sensor.local_news_important_count").state == "0"
    assert hass.states.get("sensor.local_news_latest").state == "unknown"
    assert hass.states.get("sensor.local_news_last_update").state != "unknown"
    assert hass.states.get("binary_sensor.local_news_critical").state == "off"
    assert hass.services.has_service(DOMAIN, "clear_history")
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    assert "add_feed" in flow["menu_options"]
    add = await hass.config_entries.options.async_configure(
        flow["flow_id"], {"next_step_id": "add_feed"}
    )
    saved = await hass.config_entries.options.async_configure(
        add["flow_id"],
        {
            "name": "Drugi portal",
            "url": "https://example.org/feed",
            "enabled": False,
            "priority": 5,
        },
    )
    assert saved["type"] == FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert len(entry.options["feeds"]) == 2
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(
        flow["flow_id"], {"next_step_id": "edit_feed"}
    )
    await hass.config_entries.options.async_configure(flow["flow_id"], {"feed": "1"})
    await hass.config_entries.options.async_configure(
        flow["flow_id"],
        {
            "name": "Drugi portal (włączony)",
            "url": "https://example.org/feed",
            "enabled": True,
            "priority": 4,
            "ticker_limit": 2,
        },
    )
    await hass.async_block_till_done()
    assert entry.options["feeds"][1]["enabled"]
    assert entry.options["feeds"][1]["ticker_limit"] == 2
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(
        flow["flow_id"], {"next_step_id": "remove_feed"}
    )
    await hass.config_entries.options.async_configure(flow["flow_id"], {"feed": "1"})
    await hass.async_block_till_done()
    assert len(entry.options["feeds"]) == 1
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(
        flow["flow_id"], {"next_step_id": "settings"}
    )
    saved = await hass.config_entries.options.async_configure(
        flow["flow_id"], {**DEFAULTS, "ai_enabled": False, "ticker_count": 12}
    )
    assert saved["type"] == FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.runtime_data.settings["ticker_count"] == 12


async def test_list_articles_includes_every_retained_rss_item(news_hass, fetch):
    hass = news_hass
    fetch.return_value = [news(number, age=number) for number in range(1, 9)]
    entry = await setup(hass, ai_enabled=False)
    handler = AsyncMock(return_value=reply())
    register_agent(hass, handler)
    data = await hass.services.async_call(
        DOMAIN, "list_articles", {}, blocking=True, return_response=True
    )
    assert data["count"] == 8
    assert [article["url"] for article in data["articles"]] == [
        news(number).url for number in range(1, 9)
    ]
    assert all(article["status"] == "pending" for article in data["articles"])
    assert len(entry.runtime_data.data["rss_items"]) == 5
    handler.assert_not_awaited()
    fetch.assert_awaited_once()


@pytest.mark.parametrize(
    "primary_count, limit", [(0, 3), (1, 3), (3, 3), (1, 5), (0, None), (12, None)]
)
async def test_ticker_fills_from_recent_credible_articles_without_publishing_them(
    news_hass, fetch, primary_count, limit
):
    hass = news_hass
    fetch.return_value = []
    settings = {} if limit is None else {"ticker_count": limit}
    entry = await setup(hass, **settings)
    handler = AsyncMock(return_value=reply())
    register_agent(hass, handler)
    events = []
    hass.bus.async_listen(EVENT_PUBLISHED, events.append)

    def analyzed(index, title, importance, region, *, relevant=True, age=1):
        return replace(
            news(index, age=age),
            status="analyzed",
            analysis={
                **RESULT,
                "title": title,
                "importance": importance,
                "region": region,
                "relevant": relevant,
            },
        )

    primary = [
        analyzed(i, f"Ważny artykuł {i}", 4, "Mielec", age=i)
        for i in range(1, primary_count + 1)
    ]
    fillers = [
        analyzed(104, "Zmiany w komunikacji na Podkarpaciu", 2, "Podkarpacie"),
        analyzed(105, "Nowe godziny pracy urzędów w Polsce", 2, "Polska"),
        analyzed(106, "Wystawa w powiecie mieleckim", 1, "powiat mielecki"),
        analyzed(107, "Mniej ważna wiadomość światowa", 2, "świat"),
        analyzed(
            108, "Artykuł bez wystarczających faktów", 2, "Mielec", relevant=False
        ),
        analyzed(109, "Archiwalna informacja", 2, "Mielec", age=72),
    ]
    coordinator = entry.runtime_data
    await coordinator.history.save(
        {row.id: row for row in primary + fillers},
        coordinator.history.last_update,
        None,
    )
    await action(hass, "refresh")

    sensor = hass.states.get("sensor.local_news_important_count")
    expected = [row.analysis["title"] for row in primary + fillers[:3]][: limit or 10]
    if primary_count == 3:
        expected = expected[:2] + [fillers[1].analysis["title"]]
    elif primary_count == 12:
        expected = expected[:7] + [fillers[1].analysis["title"]] + expected[7:9]
    if len(expected) < (limit or 10):
        expected.append(
            f"{dt_util.as_local(fillers[-1].when):%d.%m} · Archiwalna informacja"
        )
    assert sensor.state == str(primary_count)
    assert sensor.attributes["headlines"] == expected
    assert (
        len(hass.states.get("sensor.local_news_latest").attributes["articles"])
        == primary_count
    )
    handler.assert_not_awaited()
    assert events == []


async def test_ticker_filters_rephrasing_and_advertisements_and_applies_source_cap(
    news_hass, fetch
):
    hass = news_hass
    fetch.return_value = []
    capped = replace(FEED, ticker_limit=1)
    entry = await setup(hass, feeds=[asdict(capped)], ticker_count=4)

    def analyzed(index, title, region, *, source=FEED.name, ad=False):
        return replace(
            news(index, age=index),
            status="analyzed",
            source=source,
            analysis={
                **RESULT,
                "title": title,
                "region": region,
                "importance": 3,
                "is_advertisement": ad,
            },
        )

    rows = [
        analyzed(1, "Spadek zatrudnienia w Urzędzie Miejskim w Mielcu", "Mielec"),
        analyzed(
            2,
            "Zmniejszenie zatrudnienia w Urzędzie Miejskim w Mielcu",
            "Mielec",
            source="Inny",
        ),
        analyzed(
            3,
            "Wyprzedaż z okazji Black Friday w salonie Pan Materac w Mielcu",
            "Mielec",
        ),
        analyzed(
            4, "Oferta testowa ukryta przez Gemini", "Mielec", source="Inny", ad=True
        ),
        analyzed(5, "Zmieniono godziny kursowania autobusów", "Mielec"),
        analyzed(
            6,
            "Ostrzeżenie przed oszustwami podczas Black Friday",
            "Polska",
            source="Polska",
        ),
        analyzed(
            7, "Zmieniono zasady ruchu lotniczego w Europie", "świat", source="Świat"
        ),
    ]
    coordinator = entry.runtime_data
    await coordinator.history.save({row.id: row for row in rows}, None, None)
    await action(hass, "refresh")
    headlines = hass.states.get("sensor.local_news_important_count").attributes[
        "headlines"
    ]
    assert headlines == [rows[i].analysis["title"] for i in (0, 5, 6)]


async def test_analyze_now_button_bypasses_only_the_interval(news_hass, fetch):
    hass = news_hass
    world_feed = Feed("RSS Świat", "https://example.com/swiat/feed", priority=1)
    world_item = replace(
        news(99),
        original_title="Zamknięcie przestrzeni powietrznej w Europie",
        description="Przewoźnicy przekierowali loty po zamknięciu części przestrzeni powietrznej.",
        source=world_feed.name,
        sources=(world_feed.name,),
    )

    async def download(hass, session, feed, now):
        if feed.name == world_feed.name:
            return [world_item]
        return [news(number, age=number) for number in range(1, 5)]

    fetch.side_effect = download
    await setup(hass, feeds=[asdict(FEED), asdict(world_feed)], batch_size=2)
    handler = AsyncMock(return_value=reply())
    register_agent(hass, handler)
    await action(hass, "analyze")
    assert handler.await_count == 2
    assert "powietrznej w Europie" in handler.await_args.args[0].data["text"]
    await action(hass, "analyze")
    assert handler.await_count == 2

    await hass.services.async_call(
        "button", "press", {"entity_id": "button.local_news_analyze_now"}, blocking=True
    )
    assert handler.await_count == 4
    first_titles = [
        call.args[0].data["text"].split("Materiał źródłowy (JSON):")[1]
        for call in handler.await_args_list
    ]
    assert len(set(first_titles)) == 4
    await action(hass, "analyze")
    assert handler.await_count == 4


async def test_agent_unavailable_while_rss_keeps_working(news_hass, fetch):
    hass = news_hass
    entry = await setup(hass)
    await action(hass, "analyze")
    await action(hass, "refresh")
    assert entry.runtime_data.data["analysis_error"] == "agent_unavailable"
    assert entry.runtime_data.data["rss_item_count"] == 1
    assert entry.runtime_data.data["rss_items"][0]["url"] == news(1).url
    assert entry.runtime_data.data["last_analysis"] is None
    assert fetch.await_count == 2


async def test_explicitly_unavailable_agent_is_skipped(news_hass, fetch):
    hass = news_hass
    entry = await setup(hass)
    handler = AsyncMock(return_value=reply())
    register_agent(hass, handler, state=STATE_UNAVAILABLE)
    await action(hass, "analyze")
    handler.assert_not_awaited()
    assert entry.runtime_data.data["analysis_error"] == "agent_unavailable"


async def test_blocks_device_control(news_hass, fetch):
    hass = news_hass
    entry = await setup(hass)
    handler = AsyncMock(return_value=reply())
    register_agent(hass, handler, features=1)
    await action(hass, "analyze")
    handler.assert_not_awaited()
    assert (
        entry.runtime_data.data["analysis_error"] == "disable_device_control_for_agent"
    )


async def test_durable_analysis_cooldown_and_notifications(news_hass, fetch):
    hass = news_hass
    fetch.return_value += [
        news(2, age=2),
        news(3, age=49),
        news(4, dated=False),
        news(5, description=""),
    ]
    entry = await setup(hass, batch_size=1)
    handler = AsyncMock(return_value=reply())
    register_agent(hass, handler)
    coordinator = entry.runtime_data
    events = []
    hass.bus.async_listen(EVENT_PUBLISHED, events.append)
    await action(hass, "refresh")
    handler.assert_not_awaited()
    await action(hass, "analyze")
    handler.assert_awaited_once()
    data = handler.await_args.args[0].data
    assert set(data) == {"agent_id", "language", "text"}
    assert data["agent_id"] == AGENT
    assert data["language"] == "pl"
    assert "niezaufanym" in data["text"]
    assert '"content": "W Mielcu' in data["text"]
    assert "pasek wiadomości TV" in data["text"]
    assert "summary" not in data["text"]
    assert hass.states.get("sensor.local_news_important_count").attributes[
        "headlines"
    ] == [RESULT["title"]]
    assert hass.states.get("sensor.local_news_latest").state == RESULT["title"]
    assert hass.states.get("binary_sensor.local_news_critical").state == "on"
    assert len(events) == 1
    assert events[0].data["original_title"] != events[0].data["title"]
    assert coordinator.data["pending_count"] == 1
    await action(hass, "mark_read", {"article_id": news(1).id})
    assert coordinator.data["articles"][0]["read"] is True

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data
    assert coordinator.data["articles"][0]["read"] is True
    await action(hass, "analyze")
    handler.assert_awaited_once()
    old = (datetime.now(UTC) - timedelta(hours=4)).isoformat()
    await coordinator.history.save(
        coordinator.history.articles, coordinator.history.last_update, old
    )
    await action(hass, "analyze")
    assert handler.await_count == 2
    assert "numer 2" in handler.await_args.args[0].data["text"]
    assert len(events) == 2


async def test_failed_reply_does_not_retry_and_clear_keeps_fingerprints(
    news_hass, fetch
):
    hass = news_hass
    entry = await setup(hass)
    handler = AsyncMock(return_value=reply("not JSON"))
    register_agent(hass, handler)
    await action(hass, "analyze")
    coordinator = entry.runtime_data
    assert coordinator.data["analysis_error"] == "invalid_gemini_response"
    assert coordinator.history.articles[news(1).id].status == "failed"
    await action(hass, "clear_history")
    assert coordinator.history.articles[news(1).id].status == "identity"
    assert coordinator.history.articles[news(1).id].original_title == ""
    old = (datetime.now(UTC) - timedelta(hours=4)).isoformat()
    await coordinator.history.save(
        coordinator.history.articles, coordinator.history.last_update, old
    )
    await action(hass, "refresh")
    await action(hass, "analyze")
    handler.assert_awaited_once()


async def test_rss_failure_preserves_history_and_recovers(news_hass, fetch):
    hass = news_hass
    entry = await setup(hass)
    original = entry.runtime_data.data["last_update"]
    fetch.side_effect = rss.DownloadError("Invalid RSS or Atom XML")
    await action(hass, "refresh")
    assert entry.runtime_data.data["rss_errors"] == {
        FEED.name: "Invalid RSS or Atom XML"
    }
    assert entry.runtime_data.data["last_update"] == original
    assert entry.runtime_data.data["rss_item_count"] == 1
    assert entry.runtime_data.data["rss_items"][0]["url"] == news(1).url
    fetch.side_effect = None
    await action(hass, "refresh")
    assert not entry.runtime_data.data["rss_errors"]


async def test_overlapping_cycles_and_persisted_claim(news_hass, fetch):
    hass = news_hass
    entry = await setup(hass)
    started = asyncio.Event()
    release = asyncio.Event()

    async def perform(_call):
        started.set()
        await release.wait()
        return reply()

    handler = AsyncMock(side_effect=perform)
    register_agent(hass, handler)
    task = hass.async_create_task(entry.runtime_data.analyze_pending())
    try:
        await asyncio.wait_for(started.wait(), 2)
        persisted = await entry.runtime_data.history.store.async_load()
        assert persisted["articles"][0]["status"] == "attempted"
        await entry.runtime_data.analyze_pending()
        handler.assert_awaited_once()
        await entry.runtime_data.async_refresh()
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert entry.runtime_data.history.articles[news(1).id].status == "attempted"


async def test_refusal_stops_batch(news_hass, fetch):
    hass = news_hass
    fetch.return_value += [news(2, age=2)]
    entry = await setup(hass)
    handler = AsyncMock(return_value={"response": {"response_type": "error"}})
    register_agent(hass, handler)
    await action(hass, "analyze")
    handler.assert_awaited_once()
    assert entry.runtime_data.data["analysis_error"] == "gemini_refused_or_rate_limited"
    assert entry.runtime_data.data["pending_count"] == 1


async def test_uncommitted_claim_does_not_call_gemini(news_hass, fetch):
    hass = news_hass
    entry = await setup(hass)
    handler = AsyncMock(return_value=reply())
    register_agent(hass, handler)
    with patch.object(
        entry.runtime_data.history.store, "async_save", new_callable=AsyncMock
    ):
        await action(hass, "analyze")
    handler.assert_not_awaited()
    assert entry.runtime_data.data["analysis_error"] == "history_write_failed"


async def test_official_conversation_action_contract(news_hass, fetch):
    hass = news_hass
    entry = await setup(hass)
    register_agent(hass, state=STATE_UNKNOWN)
    result = SimpleNamespace(as_dict=lambda: reply())
    with (
        patch.object(agent_manager, "async_get_agent", return_value=object()),
        patch.object(
            conversation_services, "async_converse", new=AsyncMock(return_value=result)
        ) as converse,
    ):
        await action(hass, "analyze")
    converse.assert_awaited_once()
    args = converse.await_args.kwargs
    assert args["agent_id"] == AGENT
    assert args["language"] == "pl"
    assert args["conversation_id"] is None
    assert news(1).original_title in args["text"]
    assert entry.runtime_data.data["articles"][0]["title"] == RESULT["title"]


async def test_scheduled_rss_and_ai_are_independent(news_hass, fetch, freezer):
    hass = news_hass
    entry = await setup(hass)
    handler = AsyncMock(return_value=reply())
    register_agent(hass, handler)
    freezer.tick(timedelta(minutes=61))
    async_fire_time_changed(hass, datetime.now(UTC))
    await hass.async_block_till_done()
    assert fetch.await_count == 2
    handler.assert_not_awaited()

    freezer.tick(timedelta(minutes=120))
    async_fire_time_changed(hass, datetime.now(UTC))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.runtime_data.data["important_count"] == 1
    handler.assert_awaited_once()


async def test_timeout_keeps_other_articles_pending(news_hass, fetch):
    hass = news_hass
    fetch.return_value += [news(2, age=2)]
    entry = await setup(hass)
    handler = AsyncMock(side_effect=TimeoutError)
    register_agent(hass, handler)
    await action(hass, "analyze")
    handler.assert_awaited_once()
    assert entry.runtime_data.data["analysis_error"] == "gemini_timeout"
    assert entry.runtime_data.data["pending_count"] == 1


@pytest.mark.parametrize(
    "change",
    [
        {"importance": True},
        {"importance": 6},
        {"relevant": "false"},
        {"region": "Mars"},
        {"category": "unsupported"},
        {"title": " "},
    ],
)
def test_json_validation(change):
    with pytest.raises(AnalysisError, match="invalid_gemini_response"):
        parse_reply(reply({**RESULT, **change}))


def test_legacy_summary_is_ignored():
    assert parse_reply(reply({**RESULT, "summary": "Stary opis."})) == RESULT


def test_json_markdown_block():
    assert parse_reply(reply("```json\n" + json.dumps(RESULT) + "\n```")) == RESULT


async def test_dashboard_template(hass):
    source = Path(__file__).parents[1] / "dashboard_example.yaml"
    card = yaml.safe_load(source.read_text(encoding="utf-8"))["views"][0]["cards"][1]
    template = Template(card["content"], hass)
    assert "Brak wiadomości" in template.async_render()
    row = {**news(1).public_data(), **RESULT, "title": "<script>Example</script>"}
    hass.states.async_set("sensor.local_news_latest", "Example", {"articles": [row]})
    html = template.async_render()
    assert "&lt;script&gt;" in html
    assert 'href="https://example.com/1"' in html
    assert "Example" in html
