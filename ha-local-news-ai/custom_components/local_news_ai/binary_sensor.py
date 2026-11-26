"""Critical-news binary sensor."""

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity


async def async_setup_entry(hass, entry, async_add_entities):
    """Set up the critical-news indicator."""
    async_add_entities([CriticalNews(entry.runtime_data, entry.entry_id)])


class CriticalNews(CoordinatorEntity, BinarySensorEntity):
    """Indicate that published history contains a critical article."""

    _attr_has_entity_name = True
    _attr_translation_key = "critical"

    _attr_icon = "mdi:alert-circle-outline"

    def __init__(self, coordinator, entry_id):
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry_id}_critical"

    @property
    def suggested_object_id(self):
        return "local_news_critical"

    @property
    def is_on(self) -> bool:
        return self.coordinator.data["critical_count"] > 0
