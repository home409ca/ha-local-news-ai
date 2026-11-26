"""Durable history and deduplication managed by Home Assistant Store."""

import logging
import re
from collections import defaultdict
from dataclasses import asdict, replace
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

from homeassistant.helpers.storage import Store

from .articles import Article, from_iso, similar_title, validate_url
from .const import DOMAIN, MAX_HISTORY_DAYS, MAX_TEXT
from .gemini import validate_analysis

_LOGGER = logging.getLogger(__name__)
_STATUSES = {"pending", "attempted", "failed", "analyzed", "identity", "insufficient"}
_HASH = re.compile(r"[a-f0-9]{64}")
_TOKEN = re.compile(r"#?[a-f0-9]{16}")


def _as_article(raw: dict) -> Article:
    if (
        not isinstance(raw, dict)
        or not isinstance(raw.get("id"), str)
        or not _HASH.fullmatch(raw["id"])
    ):
        raise ValueError("Invalid article ID")
    published = raw.get("published_at") if from_iso(raw.get("published_at")) else None
    fetched = raw.get("fetched_at") if from_iso(raw.get("fetched_at")) else published
    if not fetched:
        raise ValueError("Missing article dates")
    raw_keys = raw.get("keys")
    keys = (raw["id"],)
    if isinstance(raw_keys, (list, tuple)):
        keys = tuple(
            dict.fromkeys(
                (
                    *keys,
                    *(
                        key
                        for key in raw_keys
                        if isinstance(key, str) and _HASH.fullmatch(key)
                    ),
                )
            )
        )
    signature = raw.get("signature")
    signature = (
        tuple(signature)
        if isinstance(signature, (list, tuple))
        and all(
            isinstance(token, str) and _TOKEN.fullmatch(token) for token in signature
        )
        else ()
    )
    status = raw.get("status")
    if not isinstance(status, str) or status not in _STATUSES:
        status = "identity"
    try:
        url = validate_url(raw.get("url")) if status != "identity" else ""
    except ValueError:
        url, status = "", "identity"
    try:
        analysis = (
            validate_analysis(raw.get("analysis")) if status == "analyzed" else {}
        )
    except ValueError:
        status, analysis = "failed", {}
    if status == "identity":
        return Article(
            id=raw["id"],
            keys=keys,
            signature=signature,
            fetched_at=fetched,
            published_at=published,
            status=status,
        )
    return Article(
        id=raw["id"],
        keys=keys,
        signature=signature,
        fetched_at=fetched,
        published_at=published,
        original_title=str(raw.get("original_title", ""))[:250],
        description=str(raw.get("description", ""))[:MAX_TEXT],
        url=url,
        source=str(raw.get("source", ""))[:100],
        sources=tuple(str(name)[:100] for name in raw.get("sources", ())),
        status=status,
        read=raw.get("read") is True,
        analysis=analysis,
    )


def identity_only(article: Article) -> Article:
    """Keep only deduplication data when displayed history is removed."""
    return Article(
        id=article.id,
        keys=article.keys,
        signature=article.signature,
        fetched_at=article.fetched_at,
        published_at=article.published_at,
        status="identity",
    )


def merge(incoming: list[Article], existing: dict[str, Article]) -> None:
    """Merge URLs and feed GUIDs first, then compare nearby titles."""
    by_key = {key: row.id for row in existing.values() for key in row.keys}
    by_day = defaultdict(set)
    for row in existing.values():
        by_day[row.when.date()].add(row.id)
    for row in incoming:
        day = row.when.date()
        match_id = next((by_key[key] for key in row.keys if key in by_key), None)
        if not match_id:
            nearby = set().union(
                *(by_day.get(day + timedelta(days=delta), ()) for delta in range(-2, 3))
            )
            match_id = next(
                (key for key in sorted(nearby) if similar_title(row, existing[key])),
                None,
            )
        if match_id:
            previous = existing[match_id]
            keys = tuple(dict.fromkeys((*previous.keys, *row.keys)))
            if previous.status == "identity":
                row = replace(previous, keys=keys)
            else:
                status = previous.status
                if status == "insufficient" and len(row.description) > len(
                    previous.description
                ):
                    status = "pending"
                row = replace(
                    previous,
                    keys=keys,
                    status=status,
                    sources=tuple(dict.fromkeys((*previous.sources, row.source))),
                    published_at=previous.published_at or row.published_at,
                    description=max(previous.description, row.description, key=len)
                    if status in {"pending", "insufficient"}
                    else "",
                )
        existing[row.id] = row
        by_key.update(dict.fromkeys(row.keys, row.id))
        by_day[row.when.date()].add(row.id)


class History:
    """Load valid records and write snapshots before exposing state changes."""

    def __init__(self, hass, entry_id: str) -> None:
        self.store = Store(
            hass,
            1,
            f"{DOMAIN}.{entry_id}",
            private=True,
            atomic_writes=True,
            serialize_in_event_loop=False,
        )
        self.articles: dict[str, Article] = {}
        self.last_update: str | None = None
        self.last_analysis: str | None = None

    async def load(self) -> None:
        """Recover individual valid records from a partially invalid snapshot."""
        raw = await self.store.async_load()
        if raw is None:
            path = Path(self.store.path)
            quarantined = await self.store.hass.async_add_executor_job(
                lambda: any(path.parent.glob(f"{path.name}.corrupt.*"))
            )
            if quarantined:
                raise ValueError("History was quarantined by Home Assistant")
            return
        if not isinstance(raw, dict) or not isinstance(raw.get("articles"), list):
            raise ValueError("Invalid history snapshot")
        self.last_update = (
            raw.get("last_update") if from_iso(raw.get("last_update")) else None
        )
        self.last_analysis = (
            raw.get("last_analysis") if from_iso(raw.get("last_analysis")) else None
        )
        for item in raw["articles"]:
            try:
                article = _as_article(item)
            except (TypeError, ValueError, OverflowError):
                _LOGGER.warning("Skipped an invalid Local News AI history record")
                continue
            self.articles[article.id] = article

    async def save(
        self,
        articles: dict[str, Article],
        last_update: str | None,
        last_analysis: str | None,
    ) -> None:
        """Write one atomic Store snapshot."""
        hass = self.store.hass
        if hass.is_stopping:
            raise OSError("Home Assistant is stopping")
        revision = uuid4().hex
        rows = await hass.async_add_executor_job(
            lambda: [asdict(item) for item in articles.values()]
        )
        await self.store.async_save(
            {
                "revision": revision,
                "articles": rows,
                "last_update": last_update,
                "last_analysis": last_analysis,
            }
        )
        # Store logs write errors without raising. Verify the committed snapshot
        # before dispatching a paid request or notifying about a new article.
        written = await Store(hass, 1, self.store.key, read_only=True).async_load()
        if not isinstance(written, dict) or written.get("revision") != revision:
            raise OSError("Home Assistant did not commit news history")
        self.articles = articles
        self.last_update = last_update
        self.last_analysis = last_analysis


def prune(articles: dict[str, Article], now: datetime, days: int) -> dict[str, Article]:
    """Apply visible retention and keep deduplication identities for up to 30 days."""
    retained = {}
    for key, row in articles.items():
        # Publication time prevents stale feed entries from being reimported.
        age = now - row.when
        if age >= timedelta(days=MAX_HISTORY_DAYS):
            continue
        retained[key] = identity_only(row) if age >= timedelta(days=days) else row
    return retained
