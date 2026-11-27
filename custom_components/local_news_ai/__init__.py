"""Home Assistant integration for Local News AI."""

from homeassistant.const import EVENT_HOMEASSISTANT_STOP, Platform

from .coordinator import NewsCoordinator
from .services import register_services
from .storage import History

PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR, Platform.BUTTON]


async def async_setup(hass, config):
    """Register actions once for the integration domain."""
    register_services(hass)
    return True


async def async_setup_entry(hass, entry):
    """Start a coordinator for the config entry."""
    coordinator = NewsCoordinator(hass, entry)
    try:
        await coordinator.async_config_entry_first_refresh()
        entry.runtime_data = coordinator
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except BaseException:
        await coordinator.close()
        raise
    entry.async_on_unload(
        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, coordinator.close)
    )
    coordinator.start_analysis_timer()
    return True


async def async_unload_entry(hass, entry):
    """Unload platforms, then stop background work and close the connection pool."""
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    await entry.runtime_data.close()
    return True


async def async_remove_entry(hass, entry):
    """Delete the integration's stored data when the entry is removed."""
    await History(hass, entry.entry_id).store.async_remove()
