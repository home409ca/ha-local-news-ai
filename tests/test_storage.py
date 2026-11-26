"""Verify Home Assistant Store writes to disk and reloads in a new instance."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from custom_components.local_news_ai.articles import Article, fingerprint
from custom_components.local_news_ai.storage import History, prune


@pytest.fixture
def hass_storage():
    """Use the real storage backend."""
    return {}


@pytest.fixture
def hass_config_dir(tmp_path):
    """Keep real test files in a temporary Home Assistant config directory."""
    return str(tmp_path)


async def test_disk_storage_restart_and_retention(hass):
    now = datetime.now(UTC)
    item_id = fingerprint("tested article")
    current = Article(
        id=item_id,
        keys=(item_id,),
        signature=(),
        fetched_at=now.isoformat(),
        url="https://example.com/article",
        status="attempted",
    )
    older = replace(
        current,
        id=fingerprint("older"),
        fetched_at=(now - timedelta(days=3)).isoformat(),
    )
    older = replace(older, keys=(older.id,))
    expired = replace(
        current,
        id=fingerprint("expired"),
        fetched_at=(now - timedelta(days=31)).isoformat(),
    )
    expired = replace(expired, keys=(expired.id,))
    history = History(hass, "disk_round_trip")
    await history.save(
        {a.id: a for a in (current, older, expired)}, now.isoformat(), now.isoformat()
    )
    assert await hass.async_add_executor_job(Path(history.store.path).is_file)

    restored = History(hass, "disk_round_trip")
    await restored.load()
    assert restored.last_analysis == now.isoformat()
    assert restored.articles[current.id] == current

    retained = prune(restored.articles, now, 1)
    assert retained[current.id] == current
    assert retained[older.id].status == "identity"
    assert retained[older.id].keys == older.keys
    assert not retained[older.id].url
    assert expired.id not in retained
