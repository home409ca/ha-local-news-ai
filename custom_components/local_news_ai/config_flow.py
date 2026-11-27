"""Set up Local News AI and manage RSS sources through the UI."""

from dataclasses import asdict
from urllib.parse import urlsplit

import probatio
from homeassistant.config_entries import ConfigFlow, OptionsFlowWithReload
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
)

from .articles import Feed, canonical_url
from .const import (
    DEFAULTS,
    DOMAIN,
    GEMINI_PLATFORM,
    MAX_DISPLAY,
    MAX_FEEDS,
    NAME,
    SETTING_RANGES,
)
from .gemini import agent_error
from .rss import public_url
from .ticker import AREAS

DEFAULT_FEEDS = (
    Feed("Hej.Mielec", "https://hej.mielec.pl/pl/rss.xml", priority=5),
    Feed("Urząd Miasta Mielca", "https://www.mielec.pl/feed/", priority=5),
    Feed("RMF24", "https://www.rmf24.pl/feed", priority=2),
    Feed("TVN24", "https://tvn24.pl/najnowsze.xml", priority=2),
    Feed("RMF24 Świat", "https://www.rmf24.pl/fakty/swiat/feed", priority=2),
)


def _agent_selector():
    return EntitySelector(
        EntitySelectorConfig(
            filter=[{"domain": "conversation", "integration": GEMINI_PLATFORM}],
        )
    )


def _number(low, high, unit=None):
    return NumberSelector(
        NumberSelectorConfig(
            min=low,
            max=high,
            step=1,
            mode="box",
            **({"unit_of_measurement": unit} if unit else {}),
        )
    )


def _agent_validation(hass, values: dict) -> str | None:
    if not values.get("ai_enabled") or not values.get("agent"):
        return None
    issue = agent_error(hass, values["agent"])
    # Allow saving an unavailable agent while RSS continues.
    if issue in {"agent_is_not_google_gemini", "disable_device_control_for_agent"}:
        return issue
    return None


class LocalNewsConfigFlow(ConfigFlow, domain=DOMAIN):
    """Create a single local news feed."""

    VERSION = 1

    async def async_step_user(self, user_input=None):
        """Select the Gemini agent and initial sources."""
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        errors = {}
        schema = probatio.Schema(
            {
                probatio.Optional("agent"): _agent_selector(),
                probatio.Required("ai_enabled", default=True): BooleanSelector(),
                probatio.Required("default_feeds", default=True): BooleanSelector(),
                probatio.Optional("feed_url"): TextSelector(),
            }
        )
        if user_input is not None:
            if issue := _agent_validation(self.hass, user_input):
                errors["agent"] = issue
            feeds = list(DEFAULT_FEEDS) if user_input.get("default_feeds", True) else []
            if url := user_input.get("feed_url", "").strip():
                try:
                    url = public_url(url)
                    if not any(
                        canonical_url(url) == canonical_url(feed.url) for feed in feeds
                    ):
                        host = urlsplit(url).hostname[:100]
                        if host not in {feed.name for feed in feeds}:
                            feeds.append(Feed(host, url))
                        else:
                            errors["feed_url"] = "duplicate_feed"
                except ValueError:
                    errors["feed_url"] = "invalid_url"
            if not errors:
                return self.async_create_entry(
                    title=NAME,
                    data={
                        "agent": user_input.get("agent"),
                        "ai_enabled": user_input["ai_enabled"],
                        "feeds": [asdict(feed) for feed in feeds],
                    },
                )
            schema = self.add_suggested_values_to_schema(schema, user_input)
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        """Return an options flow that reloads the config entry on save."""
        return NewsOptionsFlow()


class NewsOptionsFlow(OptionsFlowWithReload):
    """Edit settings, add a feed or select an existing feed to manage."""

    @property
    def settings(self):
        return {**DEFAULTS, **self.config_entry.data, **self.config_entry.options}

    def _save(self, **values):
        return self.async_create_entry(title="", data={**self.settings, **values})

    async def async_step_init(self, user_input=None):
        """Show only actions available for the current list of feeds."""
        count = len(self.settings["feeds"])
        options = ["settings"]
        if count < MAX_FEEDS:
            options.append("add_feed")
        if count:
            options.extend(("edit_feed", "remove_feed"))
        return self.async_show_menu(step_id="init", menu_options=options)

    async def async_step_settings(self, user_input=None):
        """Change scheduling, relevance and AI options."""
        unit = {
            "rss_interval": "min",
            "ai_interval": "min",
            "history_days": "d",
            "max_age": "h",
        }
        schema = probatio.Schema(
            {
                probatio.Optional("agent"): _agent_selector(),
                probatio.Required("area"): TextSelector(),
                probatio.Required("ai_enabled"): BooleanSelector(),
                probatio.Required("fetch_excerpt"): BooleanSelector(),
                **{
                    probatio.Required(key): _number(*bounds, unit.get(key))
                    for key, bounds in SETTING_RANGES.items()
                },
            }
        )
        errors = {}
        if user_input is not None:
            if issue := _agent_validation(self.hass, user_input):
                errors["agent"] = issue
            if not 1 <= len(user_input["area"].strip()) <= 240:
                errors["area"] = "invalid_area"
            if not any(user_input[f"ticker_weight_{area}"] for area in AREAS):
                errors["base"] = "invalid_ticker_weights"
            for key, (low, high) in SETTING_RANGES.items():
                if not low <= user_input[key] <= high or user_input[key] % 1:
                    errors[key] = "invalid_number"
            if not errors:
                values = {key: int(user_input[key]) for key in SETTING_RANGES}
                return self._save(
                    **values,
                    agent=user_input.get("agent"),
                    area=user_input["area"].strip(),
                    ai_enabled=user_input["ai_enabled"],
                    fetch_excerpt=user_input["fetch_excerpt"],
                )
        suggested = (user_input if user_input is not None else self.settings).copy()
        if not suggested.get("agent"):
            suggested.pop("agent", None)
        return self.async_show_form(
            step_id="settings",
            errors=errors,
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
        )

    async def async_step_add_feed(self, user_input=None):
        """Add an RSS or Atom source."""
        if len(self.settings["feeds"]) >= MAX_FEEDS:
            return self.async_abort(reason="too_many_feeds")
        return self._feed_form("add_feed", user_input)

    async def async_step_edit_feed(self, user_input=None):
        """Select one feed to update."""
        if user_input is None:
            return self._pick_feed("edit_feed")
        self._feed_index = int(user_input["feed"])
        return await self.async_step_feed_details()

    async def async_step_feed_details(self, user_input=None):
        """Edit the selected feed and its enabled state."""
        return self._feed_form("feed_details", user_input, self._feed_index)

    async def async_step_remove_feed(self, user_input=None):
        """Remove the selected source."""
        if user_input is None:
            return self._pick_feed("remove_feed")
        feeds = list(self.settings["feeds"])
        del feeds[int(user_input["feed"])]
        return self._save(feeds=feeds)

    def _pick_feed(self, step_id):
        options = [
            {"value": str(i), "label": data["name"]}
            for i, data in enumerate(self.settings["feeds"])
        ]
        return self.async_show_form(
            step_id=step_id,
            data_schema=probatio.Schema(
                {
                    probatio.Required("feed"): SelectSelector(
                        SelectSelectorConfig(options=options)
                    ),
                }
            ),
        )

    def _feed_form(self, step_id, values, index=None):
        feeds = list(self.settings["feeds"])
        schema = probatio.Schema(
            {
                probatio.Required("name"): TextSelector(),
                probatio.Required("url"): TextSelector(),
                probatio.Required("enabled"): BooleanSelector(),
                probatio.Required("priority"): _number(1, 5),
                probatio.Optional("ticker_limit", default=0): _number(0, MAX_DISPLAY),
            }
        )
        errors = {}
        if values is not None:
            name = values["name"].strip()
            if not 1 <= len(name) <= 100:
                errors["name"] = "invalid_name"
            try:
                url = public_url(values["url"])
            except ValueError:
                errors["url"] = "invalid_url"
            else:
                if any(
                    i != index and canonical_url(other["url"]) == canonical_url(url)
                    for i, other in enumerate(feeds)
                ):
                    errors["url"] = "duplicate_feed"
            if any(
                i != index and other["name"].casefold() == name.casefold()
                for i, other in enumerate(feeds)
            ):
                errors["name"] = "duplicate_name"
            priority = values["priority"]
            if not 1 <= priority <= 5 or priority % 1:
                errors["priority"] = "invalid_number"
            ticker_limit = values["ticker_limit"]
            if not 0 <= ticker_limit <= MAX_DISPLAY or ticker_limit % 1:
                errors["ticker_limit"] = "invalid_number"
            if not errors:
                feed = asdict(
                    Feed(name, url, values["enabled"], int(priority), int(ticker_limit))
                )
                if index is None:
                    feeds.append(feed)
                else:
                    feeds[index] = feed
                return self._save(feeds=feeds)
        defaults = {"enabled": True, "priority": 3} if index is None else feeds[index]
        return self.async_show_form(
            step_id=step_id,
            errors=errors,
            data_schema=self.add_suggested_values_to_schema(schema, values or defaults),
        )
