"""Provide diagnostics without exporting source names, URLs or article text."""

from collections import Counter


async def async_get_config_entry_diagnostics(hass, entry):
    """Return source health and article counts without publishing feed data."""
    data = entry.runtime_data.snapshot()
    return {
        "rss_source_count": len(entry.runtime_data.settings["feeds"]),
        "rss_errors": dict(Counter(data["rss_errors"].values())),
        "rss_item_count": data["rss_item_count"],
        "pending_count": data["pending_count"],
        "analysis_error": data["analysis_error"],
        "last_update": data["last_update"],
        "last_analysis": data["last_analysis"],
    }
