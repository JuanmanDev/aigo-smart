"""aigosmart.set_clean_plan: replace a litter box's whole clean schedule.

The per-slot entities (switch / time, see cat_litter.py) edit cleans that
already exist; this action adds or removes them, like the app. An empty list
clears the schedule.
"""
from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv

from .cat_litter import MAX_CLEAN_SLOTS, build_clean_plan
from .const import DOMAIN
from .helpers import is_cat_litter_device
from .set_properties import ATTR_DEVICE_ID, resolve_device

_LOGGER = logging.getLogger(__name__)

SERVICE_SET_CLEAN_PLAN = "set_clean_plan"
ATTR_TIMES = "times"

_TIME = vol.Schema({
    vol.Required("time"): cv.time,
    vol.Optional("enabled", default=True): cv.boolean,
})


def _unique_times(slots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    times = [(slot["time"].hour, slot["time"].minute) for slot in slots]
    if len(times) != len(set(times)):
        raise vol.Invalid("two cleans have the same time")
    return slots


SCHEMA = vol.Schema({
    vol.Required(ATTR_DEVICE_ID): cv.string,
    vol.Required(ATTR_TIMES): vol.All(
        cv.ensure_list, [_TIME], vol.Length(min=0, max=MAX_CLEAN_SLOTS),
        _unique_times),
})


async def async_handle_set_clean_plan(hass: HomeAssistant, call: ServiceCall) -> None:
    iot_id, state, name = resolve_device(hass, call.data[ATTR_DEVICE_ID])
    coordinator = state["coordinator"]
    dev = next((item for item in coordinator.devices if item.get("iotId") == iot_id), {})
    if not is_cat_litter_device(dev, state.get("pk_catalog", {})):
        raise ServiceValidationError(f"{name} is not a cat litter box")
    plan = build_clean_plan(call.data[ATTR_TIMES])
    _LOGGER.info("AigoSmart clean plan for %s: %s", name, plan)
    try:
        await hass.async_add_executor_job(
            state["client"].set_properties, iot_id, {"planClean": plan})
    except Exception as exc:
        raise HomeAssistantError(f"AigoSmart rejected the schedule for {name}: {exc}") from exc
    coordinator.async_set_optimistic_props(iot_id, {"planClean": plan}, hold_duration=5.0)
    await coordinator.async_refresh_device(iot_id)


def async_register(hass: HomeAssistant) -> None:
    """Register the action (idempotent)."""
    if hass.services.has_service(DOMAIN, SERVICE_SET_CLEAN_PLAN):
        return

    async def _handle(call: ServiceCall) -> None:
        await async_handle_set_clean_plan(hass, call)

    hass.services.async_register(DOMAIN, SERVICE_SET_CLEAN_PLAN, _handle, schema=SCHEMA)
