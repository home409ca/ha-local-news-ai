"""News and diagnostic sensors."""

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .articles import from_iso

DESCRIPTIONS = (
    SensorEntityDescription(
        key="important_count", translation_key="important_count", icon="mdi:newspaper"
    ),
    SensorEntityDescription(
        key="latest", translation_key="latest", icon="mdi:newspaper-variant-outline"
    ),
    SensorEntityDescription(
        key="critical_count", translation_key="critical_count", icon="mdi:alert"
    ),
    SensorEntityDescription(
        key="last_update",
        translation_key="last_update",
        device_class=SensorDeviceClass.TIMESTAMP,
    ),
    SensorEntityDescription(
        key="last_analysis",
        translation_key="last_analysis",
        device_class=SensorDeviceClass.TIMESTAMP,
    ),
)


async def async_setup_entry(hass, entry, async_add_entities):
    """Set up the five shared sensors."""
    async_add_entities(
        NewsSensor(entry.runtime_data, description, entry.entry_id)
        for description in DESCRIPTIONS
    )


class NewsSensor(CoordinatorEntity, SensorEntity):
    """Expose one value from the coordinator."""

    _attr_has_entity_name = True
    _unrecorded_attributes = frozenset(
        {"articles", "headlines", "rss_errors", "rss_items"}
    )

    def __init__(self, coordinator, description, entry_id):
        super().__init__(coordinator)
        self.entity_description = description
        key = description.key
        self._attr_unique_id = f"{entry_id}_{key}"

    @property
    def suggested_object_id(self):
        suffix = (
            "ai_last_analysis"
            if self.entity_description.key == "last_analysis"
            else self.entity_description.key
        )
        return f"local_news_{suffix}"

    @property
    def native_value(self):
        value = self.coordinator.data[self.entity_description.key]
        if self.device_class == SensorDeviceClass.TIMESTAMP:
            return from_iso(value)
        return value

    @property
    def extra_state_attributes(self):
        data = self.coordinator.data
        match self.entity_description.key:
            case "important_count":
                return {"headlines": [article["title"] for article in data["articles"]]}
            case "latest":
                return {"articles": data["articles"]}
            case "last_update":
                return {
                    "rss_item_count": data["rss_item_count"],
                    "rss_items": data["rss_items"],
                    "rss_errors": data["rss_errors"],
                }
            case "last_analysis":
                return {
                    "pending_count": data["pending_count"],
                    "analysis_error": data["analysis_error"],
                }
        return None
