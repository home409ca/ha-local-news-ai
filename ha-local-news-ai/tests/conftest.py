"""Enable loading the custom integration through Home Assistant."""

import pytest
from homeassistant.setup import async_setup_component


@pytest.fixture
async def news_hass(hass, enable_custom_integrations):
    """Load the core services required by the conversation integration."""
    assert await async_setup_component(hass, "homeassistant", {})
    return hass
