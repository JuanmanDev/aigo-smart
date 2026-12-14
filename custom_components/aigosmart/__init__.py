"""The AigoSmart integration.

Cloud control of Aigostar smart-home devices via the Alibaba IoT platform
backend used by the AigoSmart app, plus optional local ALCS control.

Autodiscovery:
  Layer 1 (cloud) — the DataUpdateCoordinator refreshes the device list every
  5 minutes; new devices trigger dispatcher signals and entities are added
  to their platforms dynamically (no reload).
  Layer 2 (LAN)   — a background ALCS multicast listener discovers devices on
  the local network and fires events (shown in HA via the device registry).
"""
from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD, Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady

from . import config_validation as cv
from .api import AigoSmartApiClient, InvalidCredentialsError, NeedSecurityCodeError
from .const import CONF_LOCAL_CONTROL, CONF_SECURITY_CODE, DOMAIN
from .coordinator import AigoDataUpdateCoordinator
from .discovery import DeviceRegistry, load_pk_catalog

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.LIGHT, Platform.SWITCH, Platform.CLIMATE, Platform.FAN,
             Platform.SENSOR, Platform.NUMBER, Platform.WATER_HEATER, Platform.SELECT,
             Platform.BUTTON, Platform.BINARY_SENSOR, Platform.TIME, Platform.EVENT]
SERVICE_SYNC = "sync_devices"
SERVICE_DISCOVER_LOCAL = "discover_local"
SERVICE_ADD_DEVICE = "add_device"
SERVICE_DISCOVER_BLE = "discover_bluetooth"

CONFIG_SCHEMA = cv.config_schema()


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    hass.data.setdefault(DOMAIN, {})
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    email = entry.data[CONF_EMAIL]
    password = entry.data[CONF_PASSWORD]
    security_code = entry.data.get(CONF_SECURITY_CODE, "")

    client = AigoSmartApiClient(email, password, security_code)

    try:
        await hass.async_add_executor_job(client.login)
    except NeedSecurityCodeError as exc:
        raise ConfigEntryAuthFailed("Security code required — re-authenticate") from exc
    except InvalidCredentialsError as exc:
        raise ConfigEntryAuthFailed(f"Login rejected — re-authenticate: {exc}") from exc
    except Exception as exc:
        raise ConfigEntryNotReady(f"Login failed: {exc}") from exc

    coordinator = AigoDataUpdateCoordinator(hass, client, entry)
    # imported here so the unit tests' Home Assistant stubs need no storage
    from homeassistant.helpers.storage import Store
    await coordinator.async_load_assumed(
        Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.assumed_state"))
    try:
        await coordinator.async_config_entry_first_refresh()
    except Exception as exc:
        raise ConfigEntryNotReady(f"First device sync failed: {exc}") from exc

    registry = DeviceRegistry()
    pk_catalog = await hass.async_add_executor_job(load_pk_catalog)

    state = {
        "hass": hass,
        "client": client,
        "coordinator": coordinator,
        "registry": registry,
        "pk_catalog": pk_catalog,
    }
    hass.data[DOMAIN][entry.entry_id] = state

    # Devices no platform can create entities for get a repair issue (one per
    # productKey) linking to the device-support form. Re-evaluated on every
    # poll, so it disappears once the device is supported or removed.
    # (imported here, like the other helpers, to keep package import acyclic)
    from .unsupported import async_update_unsupported_issues
    async_update_unsupported_issues(hass)
    entry.async_on_unload(coordinator.async_add_listener(
        lambda: async_update_unsupported_issues(hass)))

    # ---- Layer 1: cloud autodiscovery ------------------------------------
    # Entities added by platforms during async_setup_entry and via dispatcher on every new device.

    # ---- Layer 2: LAN listener -------------------------------------------
    from .local_listener import async_start_listener
    await async_start_listener(hass)

    # LAN answers only feed the address cache used by local control: cloud
    # devices are already in the registry (by iotId), so no placeholders.

    async def _async_options_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Apply option changes without a reload (credential updates reload anyway)."""
        local = bool(entry.options.get(CONF_LOCAL_CONTROL, False))
        if coordinator.local_reads != local:
            coordinator.local_reads = local
            _LOGGER.info("AigoSmart: local reads %s", "enabled" if local else "disabled")
            await coordinator.async_request_refresh()

    entry.async_on_unload(entry.add_update_listener(_async_options_updated))

    # ---- services ----------------------------------------------------------
    async def _handle_sync(call: ServiceCall) -> None:
        for eid, st in list(hass.data.get(DOMAIN, {}).items()):
            try:
                await st["coordinator"].async_refresh()
            except Exception as exc:
                _LOGGER.warning("Sync failed for %s: %s", eid, exc)

    async def _handle_discover_local(call: ServiceCall) -> None:
        found = await hass.async_add_executor_job(client.discover_local, 3.0)
        for dev in found:
            hass.bus.async_fire("aigosmart_alcs_found", {
                "addr": dev.addr, "port": dev.port,
                "productKey": dev.product_key, "deviceName": dev.device_name,
            })
        _LOGGER.info("AigoSmart local discovery: %d device(s) found", len(found))

    async def _handle_add_device(call: ServiceCall) -> None:
        """Open the Add-Device flow (BLE + WiFi enrollee discovery)."""
        await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": "add_device"})

    async def _handle_discover_ble(call: ServiceCall) -> None:
        try:
            from .ble_discovery import async_discover_aigo_ble
            found = async_discover_aigo_ble(hass)
            for d in found:
                hass.bus.async_fire("aigosmart_ble_found", d)
            _LOGGER.info("AigoSmart BLE discovery: %d device(s)", len(found))
        except Exception as exc:
            _LOGGER.warning("BLE discovery failed (bluetooth integration active?): %s", exc)

    hass.services.async_register(DOMAIN, SERVICE_SYNC, _handle_sync)
    hass.services.async_register(DOMAIN, SERVICE_DISCOVER_LOCAL, _handle_discover_local)
    hass.services.async_register(DOMAIN, SERVICE_ADD_DEVICE, _handle_add_device)
    hass.services.async_register(DOMAIN, SERVICE_DISCOVER_BLE, _handle_discover_ble)
    from .set_properties import async_register as async_register_set_properties
    async_register_set_properties(hass)
    from .feeding_plan import async_register as async_register_feeding_plan
    async_register_feeding_plan(hass)
    from .clean_plan import async_register as async_register_clean_plan
    async_register_clean_plan(hass)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id, None)
        # drop issues for devices no remaining entry has
        from .unsupported import async_update_unsupported_issues
        async_update_unsupported_issues(hass)
        if not hass.data[DOMAIN]:
            from .feeding_plan import SERVICE_SET_FEEDING_PLAN
            from .set_properties import SERVICE_SET_PROPERTIES
            for svc in (SERVICE_SYNC, SERVICE_DISCOVER_LOCAL,
                        SERVICE_ADD_DEVICE, SERVICE_DISCOVER_BLE,
                        SERVICE_SET_PROPERTIES, SERVICE_SET_FEEDING_PLAN):
                if hass.services.has_service(DOMAIN, svc):
                    hass.services.async_remove(DOMAIN, svc)
            from .local_listener import async_stop_listener
            await async_stop_listener(hass)
    return unload_ok


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Integration entry deleted: remove its repair issues and stored state."""
    from homeassistant.helpers.storage import Store
    await Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.assumed_state").async_remove()
    from .unsupported import (
        async_delete_all_unsupported_issues,
        async_update_unsupported_issues,
    )
    if not hass.data.get(DOMAIN):
        async_delete_all_unsupported_issues(hass)
    else:
        async_update_unsupported_issues(hass)
