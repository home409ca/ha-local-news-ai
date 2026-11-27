"""Home Assistant actions for fetching, analysis and article history."""

import probatio
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import SupportsResponse, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.service import async_register_admin_service

from .const import DOMAIN


@callback
def register_services(hass) -> None:
    """Register actions usable by automations and Developer Tools."""

    def coordinator():
        for entry in hass.config_entries.async_entries(DOMAIN):
            if entry.state == ConfigEntryState.LOADED:
                return entry.runtime_data
        raise ServiceValidationError("Local News AI is not configured or loaded")

    async def refresh(_call):
        await coordinator().async_refresh()

    async def analyze(_call):
        await coordinator().analyze_pending()

    async def list_articles(_call):
        articles = await coordinator().async_list_articles()
        return {"count": len(articles), "articles": articles}

    async def mark_read(call):
        if not await coordinator().mark_read(call.data["article_id"]):
            raise ServiceValidationError("This article is not in the published history")

    async def clear_history(_call):
        if not await coordinator().clear_history():
            raise ServiceValidationError("Local News AI history is unavailable")

    empty = probatio.Schema({})
    hass.services.async_register(DOMAIN, "refresh", refresh, schema=empty)
    hass.services.async_register(DOMAIN, "analyze", analyze, schema=empty)
    hass.services.async_register(
        DOMAIN,
        "list_articles",
        list_articles,
        schema=empty,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        "mark_read",
        mark_read,
        schema=probatio.Schema(
            {probatio.Required("article_id"): probatio.Match(r"^[a-f0-9]{64}$")}
        ),
    )
    async_register_admin_service(
        hass, DOMAIN, "clear_history", clear_history, schema=empty
    )
