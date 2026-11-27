"""Manual analysis button for Home Assistant."""

from homeassistant.components.button import ButtonEntity


async def async_setup_entry(hass, entry, async_add_entities):
    """Add a button for a single immediate batch."""
    async_add_entities([AnalyzeNow(entry)])


class AnalyzeNow(ButtonEntity):
    """Start one analysis cycle without waiting for the automatic interval."""

    _attr_has_entity_name = True
    _attr_translation_key = "analyze_now"
    _attr_icon = "mdi:lightning-bolt"

    def __init__(self, entry):
        self._attr_unique_id = f"{entry.entry_id}_analyze_now"
        self.coordinator = entry.runtime_data

    @property
    def suggested_object_id(self):
        return "local_news_analyze_now"

    @property
    def available(self):
        return self.coordinator.settings["ai_enabled"]

    async def async_press(self):
        await self.coordinator.analyze_pending(force=True)
