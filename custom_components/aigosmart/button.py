"""Button platform: pet feeder manual feed and cat litter actions."""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .cat_litter import setup_cat_litter_platform
from .const import DOMAIN
from .pet import setup_pet_platform


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    state = hass.data[DOMAIN][entry.entry_id]
    setup_pet_platform(hass, entry, state, "button", async_add_entities)
    setup_cat_litter_platform(hass, entry, state, "button", async_add_entities)
