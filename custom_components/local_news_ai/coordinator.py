"""Coordinate independent RSS and Gemini cycles."""

import asyncio
import logging
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from itertools import chain
from urllib.parse import urlsplit

from aiohttp import ClientError
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from . import gemini, rss
from .articles import Article, Feed, from_iso, words
from .const import (
    DEFAULTS,
    EVENT_PUBLISHED,
    MAX_DISPLAY,
    MAX_HISTORY_DAYS,
    NAME,
    REGIONS,
)
from .storage import History, identity_only, merge, prune
from .ticker import AREAS, commercial_headline, select_articles

_LOGGER = logging.getLogger(__name__)
_RSS_ERRORS = (ClientError, OSError, TimeoutError, ValueError, rss.DownloadError)


class NewsCoordinator(DataUpdateCoordinator[dict]):
    """Fetch feeds, persist records and publish accepted analyses."""

    def __init__(self, hass, entry) -> None:
        self.settings = {**DEFAULTS, **entry.data, **entry.options}
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=NAME,
            update_interval=timedelta(minutes=self.settings["rss_interval"]),
            always_update=False,
        )
        self.feeds = [
            Feed(**data) for data in self.settings.get("feeds", []) if data["enabled"]
        ]
        self._priorities = {feed.name: feed.priority for feed in self.feeds}
        self.history = History(hass, entry.entry_id)
        self.session = rss.new_session()
        self._data_lock = asyncio.Lock()
        self._analysis_lock = asyncio.Lock()
        self._rss_lock = asyncio.Lock()
        self._stop_timer = None
        self._scheduled = None
        self._closed = False
        self._storage_ok = True
        self._volatile: dict[str, Article] = {}
        self.rss_errors: dict[str, str] = {}
        self.ai_error: str | None = None

    async def _async_setup(self) -> None:
        try:
            await self.history.load()
        except (OSError, HomeAssistantError, KeyError, TypeError, ValueError) as err:
            self._storage_ok = False
            _LOGGER.error(
                "Cannot read Local News AI history. AI is paused (%s)",
                type(err).__name__,
            )

    @callback
    def start_analysis_timer(self) -> None:
        """Schedule AI independently from the RSS coordinator."""
        if self.settings["ai_enabled"]:
            self._stop_timer = async_track_time_interval(
                self.hass,
                self._schedule_analysis,
                timedelta(minutes=self.settings["ai_interval"]),
            )

    @callback
    def _schedule_analysis(self, _now) -> None:
        if self._closed or (self._scheduled and not self._scheduled.done()):
            return
        self._scheduled = self.config_entry.async_create_background_task(
            self.hass, self.analyze_pending(), "Local News AI analysis"
        )

    async def close(self, _event=None) -> None:
        """Stop periodic work and let any in-flight mutation finish."""
        if self._closed:
            return
        self._closed = True
        if self._stop_timer:
            self._stop_timer()
        await self.async_shutdown()
        # Wait for durable writes and current calls before an options reload
        # can create a second instance for this config entry.
        async with self._analysis_lock, self._rss_lock, self._data_lock:
            await self.session.close()

    async def _async_update_data(self) -> dict:
        async with self._rss_lock:
            if self._closed:
                return self.snapshot()
            return await self._fetch()

    async def _fetch(self) -> dict:
        now = datetime.now(UTC)
        semaphore = asyncio.Semaphore(5)

        async def fetch(feed):
            async with semaphore:
                return await rss.fetch_feed(self.hass, self.session, feed, now)

        results = await asyncio.gather(
            *(fetch(feed) for feed in self.feeds), return_exceptions=True
        )
        incoming = []
        errors = {}
        success = False
        for feed, result in zip(self.feeds, results, strict=True):
            if isinstance(result, _RSS_ERRORS):
                # Log only the configured name and error class. URLs can contain secrets.
                detail = (
                    str(result)
                    if isinstance(result, rss.DownloadError)
                    else type(result).__name__
                )
                errors[feed.name] = detail
                if self.rss_errors.get(feed.name) != detail:
                    _LOGGER.warning("RSS feed %s failed (%s)", feed.name, detail)
            elif isinstance(result, BaseException):
                raise result
            else:
                success = True
                incoming.extend(
                    x for x in result if now - x.when < timedelta(days=MAX_HISTORY_DAYS)
                )

        self.rss_errors = errors
        if success:
            self._volatile = {}
        async with self._data_lock:
            articles = dict(
                self.history.articles if self._storage_ok else self._volatile
            )
            retained = await self.hass.async_add_executor_job(
                self._merge_and_prune,
                incoming,
                articles,
                now,
            )
            last_update = now.isoformat() if success else self.history.last_update
            if not self._storage_ok:
                self._volatile = retained
                self.history.last_update = last_update
            elif (
                retained != self.history.articles
                or last_update != self.history.last_update
            ):
                await self.history.save(
                    retained, last_update, self.history.last_analysis
                )
        return self.snapshot()

    def _merge_and_prune(self, incoming, articles, now):
        merge(incoming, articles)
        return prune(articles, now, self.settings["history_days"])

    def _local_rank(self, article: Article) -> int:
        text = set(words(f"{article.original_title} {article.description}"))
        if any(word.startswith("podleszan") for word in text):
            text.add("podleszany")
        if any(word.startswith(("mielec", "mielc")) for word in text):
            text.add("mielec")
        groups = [set(words(group)) for group in self.settings["area"].split(",")]
        return max(
            (
                rank
                for rank, group in enumerate(reversed(groups), 1)
                if group and group.issubset(text)
            ),
            default=0,
        )

    def _pending(self, now: datetime) -> list[Article]:
        cutoff = now - timedelta(hours=self.settings["max_age"])

        return [
            row
            for row in self.history.articles.values()
            if row.status == "pending"
            and row.published_at
            and row.when >= cutoff
            and any(source in self._priorities for source in row.sources)
            and (len(row.description) >= 35 or self.settings["fetch_excerpt"])
        ]

    async def analyze_pending(self, *, force: bool = False) -> None:
        """Analyze one batch, optionally bypassing the interval for the immediate button."""
        if (
            self._closed
            or self.hass.is_stopping
            or self._analysis_lock.locked()
            or not self.settings["ai_enabled"]
        ):
            return
        async with self._analysis_lock:
            try:
                await self._analyze(force=force)
            except (OSError, HomeAssistantError) as err:
                self.ai_error = "history_write_failed"
                _LOGGER.error(
                    "Cannot commit Local News AI history (%s)", type(err).__name__
                )
            self._notify()

    async def _analyze(self, *, force: bool) -> None:
        if not self._storage_ok:
            self.ai_error = "history_unavailable"
            return
        agent = self.settings.get("agent")
        if error := gemini.agent_error(self.hass, agent):
            if self.ai_error != error:
                _LOGGER.warning("Local News AI is paused (%s)", error)
            self.ai_error = error
            return
        now = datetime.now(UTC)
        last = from_iso(self.history.last_analysis)
        if (
            not force
            and last
            and now - last < timedelta(minutes=self.settings["ai_interval"])
        ):
            return
        self.ai_error = None
        candidates = sorted(
            self._pending(now),
            key=lambda row: (
                self._local_rank(row),
                max(self._priorities.get(source, 0) for source in row.sources),
                row.when,
            ),
            reverse=True,
        )
        batch = candidates[: self.settings["batch_size"]]
        if self.settings["ticker_weight_world"] and len(batch) > 1:
            world_sources = {
                feed.name
                for feed in self.feeds
                if {"swiat", "world"}.intersection(
                    words(f"{feed.name} {urlsplit(feed.url).path}")
                )
            }
            if world_sources and not any(
                world_sources.intersection(row.sources) for row in batch
            ):
                world_candidate = next(
                    (
                        row
                        for row in candidates[len(batch) :]
                        if world_sources.intersection(row.sources)
                    ),
                    None,
                )
                if world_candidate:
                    batch[-1] = world_candidate
        started_at = None
        for row in batch:
            if self._closed:
                break
            evidence = row.description
            if self.settings["fetch_excerpt"] and len(evidence) < 180:
                try:
                    excerpt = await rss.fetch_excerpt(self.hass, self.session, row.url)
                except _RSS_ERRORS as err:
                    _LOGGER.debug(
                        "Article excerpt unavailable (%s)", type(err).__name__
                    )
                else:
                    if excerpt and excerpt not in evidence:
                        evidence = f"{evidence}\n{excerpt}".strip()
            if self._closed:
                break
            if (
                len(evidence) < 35
                or evidence.casefold() == row.original_title.casefold()
            ):
                await self._finish(row.id, "insufficient")
                continue
            if error := gemini.agent_error(self.hass, agent):
                self.ai_error = error
                break
            if started_at is None:
                started_at = datetime.now(UTC).isoformat()
            if not await self._reserve(row.id, started_at):
                continue
            try:
                result = await gemini.analyze(
                    self.hass, agent, self.settings["area"], row, evidence
                )
            except gemini.AnalysisError as err:
                self.ai_error = err.code
                _LOGGER.warning("Local News AI analysis failed (%s)", err.code)
                await self._finish(row.id, "failed")
                if err.stop_cycle:
                    break
            else:
                changed = await self._finish(row.id, "analyzed", result)
                if changed and self._accepted(changed):
                    self.hass.bus.async_fire(EVENT_PUBLISHED, changed.public_data())

    async def _reserve(self, article_id: str, at: str) -> bool:
        # Save the claim before contacting Gemini. A restart after dispatch
        # leaves this item consumed even if the response never came back.
        async with self._data_lock:
            row = self.history.articles.get(article_id)
            if not row or row.status != "pending":
                return False
            articles = dict(self.history.articles)
            articles[article_id] = replace(row, status="attempted", description="")
            await self.history.save(articles, self.history.last_update, at)
            return True

    async def _finish(self, article_id: str, status: str, outcome: dict | None = None):
        async with self._data_lock:
            row = self.history.articles.get(article_id)
            if not row or row.status not in {"pending", "attempted"}:
                return None
            updated = replace(
                row,
                status=status,
                analysis=outcome or {},
                description=row.description if status == "insufficient" else "",
            )
            articles = {**self.history.articles, article_id: updated}
            await self.history.save(
                articles, self.history.last_update, self.history.last_analysis
            )
            return updated

    @staticmethod
    def _eligible_for_display(row: Article) -> bool:
        return (
            row.status == "analyzed"
            and row.analysis["relevant"]
            and not row.analysis.get("is_advertisement", False)
            and not commercial_headline(row.analysis["title"])
            and not commercial_headline(row.original_title)
            and (row.analysis["region"] != "świat" or row.analysis["importance"] >= 3)
        )

    def _accepted(self, row: Article) -> bool:
        return (
            self._eligible_for_display(row)
            and row.analysis["importance"] >= self.settings["min_importance"]
        )

    def _ticker_headlines(
        self, ranked: list[Article], visible: list[Article], now: datetime
    ) -> list[str]:
        limit = self.settings["ticker_count"]
        cutoff = now - timedelta(hours=self.settings["max_age"])
        threshold = self.settings["min_importance"]
        reserve = sorted(
            (
                row
                for row in visible
                if self._eligible_for_display(row)
                and row.analysis["importance"] < threshold
            ),
            key=lambda row: (
                -row.analysis["importance"],
                REGIONS.index(row.analysis["region"]),
                -row.when.timestamp(),
            ),
        )
        groups = (
            (row for row in ranked if row.when >= cutoff),
            (row for row in reserve if row.when >= cutoff),
            (row for row in ranked if row.when < cutoff),
            (row for row in reserve if row.when < cutoff),
        )
        weights = {area: self.settings[f"ticker_weight_{area}"] for area in AREAS}
        caps = {
            feed["name"]: feed.get("ticker_limit", 0)
            for feed in self.settings.get("feeds", [])
        }
        selected = select_articles(chain.from_iterable(groups), weights, limit, caps)
        return [
            row.analysis["title"]
            if row.when >= cutoff
            else f"{dt_util.as_local(row.when):%d.%m} · {row.analysis['title']}"
            for row in selected
        ]

    def snapshot(self) -> dict:
        """Build a bounded snapshot of published articles and source status."""
        visible = list(
            (self.history.articles if self._storage_ok else self._volatile).values()
        )
        now = datetime.now(UTC)
        accepted = [row for row in visible if self._accepted(row)]
        ranked = sorted(
            accepted,
            key=lambda row: (
                row.analysis["importance"] == 5,
                self._local_rank(row),
                -REGIONS.index(row.analysis["region"]),
                row.analysis["importance"],
                row.when,
            ),
            reverse=True,
        )
        newest = max(accepted, key=lambda row: row.when, default=None)
        recent = sorted(
            (row for row in visible if row.status != "identity"),
            key=lambda row: row.when,
            reverse=True,
        )[:5]
        agent_issue = (
            gemini.agent_error(self.hass, self.settings.get("agent"))
            if self.settings["ai_enabled"]
            else None
        )
        analysis_error = None
        if not self._storage_ok:
            analysis_error = "history_unavailable"
        elif self.settings["ai_enabled"]:
            analysis_error = agent_issue or self.ai_error
        return {
            "articles": [row.public_data() for row in ranked[:MAX_DISPLAY]],
            "headlines": self._ticker_headlines(ranked, visible, now),
            "latest": newest.analysis["title"] if newest else None,
            "important_count": len(accepted),
            "critical_count": sum(row.analysis["importance"] == 5 for row in accepted),
            "pending_count": len(self._pending(now)) if self._storage_ok else 0,
            "rss_item_count": sum(row.status != "identity" for row in visible),
            "rss_items": [
                {
                    "original_title": row.original_title,
                    "url": row.url,
                    "source": row.source,
                    "published_at": row.published_at,
                }
                for row in recent
            ],
            "last_update": self.history.last_update,
            "last_analysis": self.history.last_analysis,
            "rss_errors": dict(self.rss_errors),
            "analysis_error": analysis_error,
        }

    @callback
    def _notify(self) -> None:
        # AI and service updates must not reset the coordinator's RSS timer.
        self.data = self.snapshot()
        self.async_update_listeners()

    async def async_list_articles(self) -> list[dict]:
        """Export the retained RSS articles regardless of their analysis status."""
        articles = self.history.articles if self._storage_ok else self._volatile

        def export():
            ordered = sorted(
                (row for row in articles.values() if row.status != "identity"),
                key=lambda row: row.when,
                reverse=True,
            )
            return [row.public_data() for row in ordered]

        return await self.hass.async_add_executor_job(export)

    async def mark_read(self, article_id: str) -> bool:
        """Persist the read flag for an existing published record."""
        async with self._data_lock:
            row = self.history.articles.get(article_id)
            if (
                self._closed
                or not self._storage_ok
                or not row
                or not self._accepted(row)
            ):
                return False
            if not row.read:
                articles = {
                    **self.history.articles,
                    article_id: replace(row, read=True),
                }
                await self.history.save(
                    articles, self.history.last_update, self.history.last_analysis
                )
        self._notify()
        return True

    async def clear_history(self) -> bool:
        """Clear history while preventing previously dispatched items from being resent."""
        async with self._analysis_lock, self._data_lock:
            if self._closed or not self._storage_ok:
                return False
            identities = {
                key: identity_only(row)
                for key, row in self.history.articles.items()
                if row.status not in {"pending", "insufficient"}
            }
            await self.history.save(
                identities, self.history.last_update, self.history.last_analysis
            )
        self._notify()
        return True
