"""Switch platform: smart plugs/sockets + fan buzzer sub-entities."""
from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .airfryer import make_airfryer_entities
from .cat_litter import setup_cat_litter_platform
from .commander import get_commander
from .const import (
    DOMAIN,
    PROP_AQUARIUM_CHILD_LOCK,
    PROP_AQUARIUM_CUE_SOUND,
    PROP_AQUARIUM_FEED_PROTECT,
    PROP_AQUARIUM_FEED_REMIND,
    PROP_AQUARIUM_IND_MODE,
    PROP_AQUARIUM_POWER,
    PROP_AQUARIUM_RHYTHM_ENABLE,
    PROP_FAN_BUZZER,
)
from .coordinator import EVENT_DEVICES_CHANGED, AigoDataUpdateCoordinator
from .discovery import DeviceRegistry, platform_for_device
from .helpers import is_aquarium_device, is_fan_device
from .pet import setup_pet_platform

_LOGGER = logging.getLogger(__name__)

PROP_SWITCH = "PowerSwitch"
PROP_SWITCH_ALT = "Switch"
PROP_LIGHT_SWITCH = "LightSwitch"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    state = hass.data[DOMAIN][entry.entry_id]
    coordinator: AigoDataUpdateCoordinator = state["coordinator"]
    registry: DeviceRegistry = state["registry"]
    pk_catalog: dict = state.get("pk_catalog", {})
    registry.register("switch")

    known_switches = registry._known["switch"]

    def _make_entities() -> list:
        out = []
        for dev in coordinator.devices:
            iot_id = dev.get("iotId", "")
            if not iot_id:
                continue

            # aquarium sub-entities
            if is_aquarium_device(dev, pk_catalog):
                props = coordinator.props.get(iot_id, {})
                # Master Power (powerstate)
                if PROP_AQUARIUM_POWER in props and f"{iot_id}_power" not in known_switches:
                    known_switches.add(f"{iot_id}_power")
                    out.append(AigoSmartAquariumPower(coordinator, dev, state))
                # Child Lock
                if PROP_AQUARIUM_CHILD_LOCK in props and f"{iot_id}_child_lock" not in known_switches:
                    known_switches.add(f"{iot_id}_child_lock")
                    out.append(AigoSmartAquariumChildLock(coordinator, dev, state))
                # Buzzer/CueSound
                if PROP_AQUARIUM_CUE_SOUND in props and f"{iot_id}_buzzer" not in known_switches:
                    known_switches.add(f"{iot_id}_buzzer")
                    out.append(AigoSmartAquariumBuzzer(coordinator, dev, state))
                # Status Indicator LED
                if PROP_AQUARIUM_IND_MODE in props and f"{iot_id}_indicator" not in known_switches:
                    known_switches.add(f"{iot_id}_indicator")
                    out.append(AigoSmartAquariumIndicator(coordinator, dev, state))
                # Feeding Protection
                if PROP_AQUARIUM_FEED_PROTECT in props and f"{iot_id}_feed_protect" not in known_switches:
                    known_switches.add(f"{iot_id}_feed_protect")
                    out.append(AigoSmartAquariumFeedProtect(coordinator, dev, state))
                # Overfeeding Reminder
                if PROP_AQUARIUM_FEED_REMIND in props and f"{iot_id}_feed_remind" not in known_switches:
                    known_switches.add(f"{iot_id}_feed_remind")
                    out.append(AigoSmartAquariumFeedRemind(coordinator, dev, state))
                # Rhythm Mode
                if PROP_AQUARIUM_RHYTHM_ENABLE in props and f"{iot_id}_rhythm" not in known_switches:
                    known_switches.add(f"{iot_id}_rhythm")
                    out.append(AigoSmartAquariumRhythm(coordinator, dev, state))
                continue

            # fan buzzer sub-entity (fans get their own switch for the beep)
            if is_fan_device(dev):
                if PROP_FAN_BUZZER in coordinator.props.get(iot_id, {}) and f"{iot_id}_buzzer" not in known_switches:
                    known_switches.add(f"{iot_id}_buzzer")
                    out.append(AigoFanBuzzer(coordinator, dev, state))
                continue

            if platform_for_device(dev, pk_catalog) == "switch" and iot_id not in known_switches:
                known_switches.add(iot_id)
                out.append(AigoSmartSwitch(coordinator, dev, state))
        return out

    @callback
    def _async_handle_new(*_args) -> None:
        new = _make_entities()
        if new:
            async_add_entities(new)

    _async_handle_new()
    entry.async_on_unload(
        hass.bus.async_listen(EVENT_DEVICES_CHANGED, _async_handle_new))
    # Also re-check on every poll: these entities are gated on properties,
    # which can arrive after startup (device offline at boot, slow first
    # poll). registry._known prevents duplicates.
    entry.async_on_unload(coordinator.async_add_listener(_async_handle_new))

    # Air fryer entities (dynamic: re-checked on every coordinator update)
    def _make_airfryer() -> list:
        return make_airfryer_entities(
            "switch", coordinator, state, pk_catalog,
            registry._known["switch"])

    @callback
    def _async_handle_airfryer(*_args) -> None:
        new = _make_airfryer()
        if new:
            async_add_entities(new)

    _async_handle_airfryer()
    entry.async_on_unload(
        hass.bus.async_listen(EVENT_DEVICES_CHANGED, _async_handle_airfryer))
    entry.async_on_unload(coordinator.async_add_listener(_async_handle_airfryer))

    # Pet fountains / feeders (dynamic, like the air fryer)
    setup_pet_platform(hass, entry, state, "switch", async_add_entities)
    setup_cat_litter_platform(hass, entry, state, "switch", async_add_entities)


class AigoSmartSwitch(CoordinatorEntity, SwitchEntity):
    _attr_has_entity_name = True
    _attr_name = None

    def __init__(self, coordinator: AigoDataUpdateCoordinator, dev: dict,
                 state: dict | None = None) -> None:
        super().__init__(coordinator)
        self._coordinator = coordinator
        self._dev = dev
        self._iot_id = dev.get("iotId", "")
        self._attr_unique_id = self._iot_id
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._iot_id)},
            name=dev.get("nickName") or dev.get("deviceName") or "Aigo plug",
            manufacturer="Aigostar",
            model=dev.get("productName") or dev.get("productKey") or "smart plug",
        )
        self._is_on = False
        # Online state resolved by the coordinator (listBinding status is
        # unreliable — verified via /thing/status/get when ambiguous)
        self._available = coordinator.is_device_online(self._iot_id)
        self._prop = PROP_SWITCH
        self._warned_no_prop = False
        self._commander = get_commander(state, self._iot_id) if state else None
        self._apply(coordinator.props.get(self._iot_id, {}))

    @property
    def available(self) -> bool:
        # Unavailable when the coordinator is failing (expired session) OR
        # the device itself is offline. CoordinatorEntity's default `available`
        # only tracks coordinator success, so per-device state needs this
        # explicit override.
        return self._available and self.coordinator.last_update_success

    @property
    def is_on(self) -> bool:
        return self._is_on

    @callback
    def _handle_coordinator_update(self) -> None:
        props = self._coordinator.props.get(self._iot_id, {})
        self._available = self._coordinator.is_device_online(self._iot_id)
        if props and not (
            self._commander and self._commander.in_skip()
        ):
            self._apply(props)
        self.async_write_ha_state()

    def _apply(self, props: dict) -> None:
        if PROP_SWITCH in props:
            self._prop = PROP_SWITCH
            self._is_on = bool(props[PROP_SWITCH])
        elif PROP_SWITCH_ALT in props:
            self._prop = PROP_SWITCH_ALT
            self._is_on = bool(props[PROP_SWITCH_ALT])
        elif PROP_LIGHT_SWITCH in props:
            self._prop = PROP_LIGHT_SWITCH
            self._is_on = bool(props[PROP_LIGHT_SWITCH])
        elif props and not self._warned_no_prop:
            # Mapped to "switch" by category, but the device has no on/off
            # property this entity knows: every command would fail with
            # 5092 "property not found". Say so instead of failing silently.
            self._warned_no_prop = True
            _LOGGER.warning(
                "AigoSmart: '%s' (category=%s, productKey=%s) was set up as a plain "
                "switch but has none of %s, so it cannot be controlled yet. Its "
                "properties are: %s. Please open an issue with the device's "
                "'Download diagnostics' file",
                self._dev.get("nickName") or self._dev.get("deviceName"),
                self._dev.get("categoryKey"), self._dev.get("productKey"),
                ", ".join((PROP_SWITCH, PROP_SWITCH_ALT, PROP_LIGHT_SWITCH)),
                ", ".join(sorted(props)))

    async def async_turn_on(self, **kwargs: Any) -> None:
        prev = self._is_on
        self._is_on = True
        self.async_write_ha_state()
        if self._commander is not None:
            await self._commander.async_send({self._prop: 1})
        else:
            try:
                await self.hass.async_add_executor_job(
                    self._coordinator.client.set_properties,
                    self._iot_id, {self._prop: 1},
                )
            except Exception as exc:
                _LOGGER.warning("AigoSmart switch turn_on failed for %s: %s",
                                 self._iot_id, exc)
                self._is_on = prev
                self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        prev = self._is_on
        self._is_on = False
        self.async_write_ha_state()
        if self._commander is not None:
            await self._commander.async_send({self._prop: 0})
        else:
            try:
                await self.hass.async_add_executor_job(
                    self._coordinator.client.set_properties,
                    self._iot_id, {self._prop: 0},
                )
            except Exception as exc:
                _LOGGER.warning("AigoSmart switch turn_off failed for %s: %s",
                                 self._iot_id, exc)
                self._is_on = prev
                self.async_write_ha_state()

    async def async_will_remove_from_hass(self) -> None:
        """Flush any pending local-first writes before removal."""
        if self._commander is not None:
            await self._commander.async_flush()
        await super().async_will_remove_from_hass()

class AigoSmartAquariumSwitch(CoordinatorEntity, SwitchEntity):
    """Base switch for aquarium sub-entities with strict property isolation."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: AigoDataUpdateCoordinator,
        dev: dict,
        state: dict | None,
        prop_key: str,
        name: str,
        unique_suffix: str,
        icon: str | None = None,
    ) -> None:
        super().__init__(coordinator)
        self._coordinator = coordinator
        self._dev = dev
        self._iot_id = dev.get("iotId", "")
        self._prop = prop_key
        self._attr_name = name
        self._attr_unique_id = f"{self._iot_id}_{unique_suffix}"
        if icon:
            self._attr_icon = icon

        name_dev = dev.get("nickName") or dev.get("deviceName") or "Aigo Aquarium"
        fw = dev.get("firmwareVersion") or dev.get("moduleVersion") or None
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._iot_id)},
            name=name_dev,
            manufacturer="Aigostar",
            model=dev.get("productName") or dev.get("productKey") or "smart aquarium",
            sw_version=fw,
            configuration_url="https://www.aigostar.com",
        )
        self._is_on = False
        self._available = coordinator.is_device_online(self._iot_id)
        self._commander = get_commander(state, self._iot_id) if state else None
        self._apply(coordinator.props.get(self._iot_id, {}))

    @property
    def available(self) -> bool:
        return self._available and self.coordinator.last_update_success

    @property
    def is_on(self) -> bool:
        return self._is_on

    @callback
    def _handle_coordinator_update(self) -> None:
        props = self._coordinator.props.get(self._iot_id, {})
        self._available = self._coordinator.is_device_online(self._iot_id)
        if props:
            self._apply(props)
        self.async_write_ha_state()

    def _apply(self, props: dict) -> None:
        if self._prop in props:
            try:
                self._is_on = bool(int(props[self._prop]))
            except (TypeError, ValueError):
                self._is_on = bool(props[self._prop])

    async def async_turn_on(self, **kwargs: Any) -> None:
        prev = self._is_on
        self._is_on = True
        self.async_write_ha_state()
        _LOGGER.debug(
            "AigoSmart aquarium switch turn_on: iot_id=%s entity=%s prop=%s",
            self._iot_id, self._attr_name, self._prop,
        )
        self._coordinator.async_set_optimistic_props(
            self._iot_id, {self._prop: 1}, hold_duration=5.0
        )
        if self._commander is not None:
            await self._commander.async_send({self._prop: 1})
        else:
            try:
                await self.hass.async_add_executor_job(
                    self._coordinator.client.set_properties,
                    self._iot_id, {self._prop: 1},
                )
            except Exception as exc:
                _LOGGER.warning(
                    "AigoSmart aquarium switch turn_on failed for %s (%s): %s",
                    self._iot_id, self._prop, exc,
                )
                self._is_on = prev
                self._coordinator.clear_optimistic_props(self._iot_id)
                self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        prev = self._is_on
        self._is_on = False
        self.async_write_ha_state()
        _LOGGER.debug(
            "AigoSmart aquarium switch turn_off: iot_id=%s entity=%s prop=%s",
            self._iot_id, self._attr_name, self._prop,
        )
        self._coordinator.async_set_optimistic_props(
            self._iot_id, {self._prop: 0}, hold_duration=5.0
        )
        if self._commander is not None:
            await self._commander.async_send({self._prop: 0})
        else:
            try:
                await self.hass.async_add_executor_job(
                    self._coordinator.client.set_properties,
                    self._iot_id, {self._prop: 0},
                )
            except Exception as exc:
                _LOGGER.warning(
                    "AigoSmart aquarium switch turn_off failed for %s (%s): %s",
                    self._iot_id, self._prop, exc,
                )
                self._is_on = prev
                self._coordinator.clear_optimistic_props(self._iot_id)
                self.async_write_ha_state()

    async def async_will_remove_from_hass(self) -> None:
        """Flush any pending writes before removal."""
        if self._commander is not None:
            await self._commander.async_flush()
        await super().async_will_remove_from_hass()


class AigoSmartAquariumPower(AigoSmartAquariumSwitch):
    """Master power switch for the aquarium."""

    def __init__(self, coordinator: AigoDataUpdateCoordinator, dev: dict,
                 state: dict | None = None) -> None:
        super().__init__(
            coordinator, dev, state,
            prop_key=PROP_AQUARIUM_POWER,
            name="Power",
            unique_suffix="power",
            icon="mdi:power",
        )


class AigoSmartAquariumChildLock(AigoSmartAquariumSwitch):
    """Child lock switch for the aquarium."""

    def __init__(self, coordinator: AigoDataUpdateCoordinator, dev: dict,
                 state: dict | None = None) -> None:
        super().__init__(
            coordinator, dev, state,
            prop_key=PROP_AQUARIUM_CHILD_LOCK,
            name="Child Lock",
            unique_suffix="child_lock",
            icon="mdi:lock",
        )


class AigoSmartAquariumBuzzer(AigoSmartAquariumSwitch):
    """Buzzer sound switch for the aquarium."""

    def __init__(self, coordinator: AigoDataUpdateCoordinator, dev: dict,
                 state: dict | None = None) -> None:
        super().__init__(
            coordinator, dev, state,
            prop_key=PROP_AQUARIUM_CUE_SOUND,
            name="Buzzer",
            unique_suffix="buzzer",
            icon="mdi:volume-high",
        )


class AigoSmartAquariumIndicator(AigoSmartAquariumSwitch):
    """Status indicator LED switch for the aquarium."""

    def __init__(self, coordinator: AigoDataUpdateCoordinator, dev: dict,
                 state: dict | None = None) -> None:
        super().__init__(
            coordinator, dev, state,
            prop_key=PROP_AQUARIUM_IND_MODE,
            name="Status Indicator",
            unique_suffix="indicator",
            icon="mdi:led-on",
        )


class AigoSmartAquariumFeedProtect(AigoSmartAquariumSwitch):
    """Feeding protection switch for the aquarium."""

    def __init__(self, coordinator: AigoDataUpdateCoordinator, dev: dict,
                 state: dict | None = None) -> None:
        super().__init__(
            coordinator, dev, state,
            prop_key=PROP_AQUARIUM_FEED_PROTECT,
            name="Feeding Protection",
            unique_suffix="feed_protect",
            icon="mdi:shield-check",
        )


class AigoSmartAquariumFeedRemind(AigoSmartAquariumSwitch):
    """Overfeeding reminder switch for the aquarium."""

    def __init__(self, coordinator: AigoDataUpdateCoordinator, dev: dict,
                 state: dict | None = None) -> None:
        super().__init__(
            coordinator, dev, state,
            prop_key=PROP_AQUARIUM_FEED_REMIND,
            name="Overfeeding Reminder",
            unique_suffix="feed_remind",
            icon="mdi:bell-alert",
        )


class AigoSmartAquariumRhythm(AigoSmartAquariumSwitch):
    """Rhythm mode switch for the aquarium."""

    def __init__(self, coordinator: AigoDataUpdateCoordinator, dev: dict,
                 state: dict | None = None) -> None:
        super().__init__(
            coordinator, dev, state,
            prop_key=PROP_AQUARIUM_RHYTHM_ENABLE,
            name="Rhythm Mode",
            unique_suffix="rhythm",
            icon="mdi:music",
        )


class AigoFanBuzzer(CoordinatorEntity, SwitchEntity):
    """Key beep on/off for a fan (buzzerSwitch)."""

    _attr_name = "Key beep"
    _attr_icon = "mdi:volume-high"

    def __init__(self, coordinator: AigoDataUpdateCoordinator, dev: dict,
                 state: dict | None = None) -> None:
        super().__init__(coordinator)
        self._coordinator = coordinator
        self._iot_id = dev.get("iotId", "")
        self._attr_unique_id = f"{self._iot_id}_buzzer"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._iot_id)},
            name=dev.get("nickName") or dev.get("deviceName") or "Aigo fan",
            manufacturer="Aigostar",
            model=dev.get("productName") or "",
        )
        self._is_on = False
        self._available = coordinator.is_device_online(self._iot_id)
        self._commander = get_commander(state, self._iot_id) if state else None
        self._apply(coordinator.props.get(self._iot_id, {}))

    @property
    def available(self) -> bool:
        return self._available and self.coordinator.last_update_success

    @property
    def is_on(self) -> bool:
        return self._is_on

    @callback
    def _handle_coordinator_update(self) -> None:
        props = self._coordinator.props.get(self._iot_id, {})
        self._available = self._coordinator.is_device_online(self._iot_id)
        if PROP_FAN_BUZZER in props:
            self._is_on = bool(int(props[PROP_FAN_BUZZER]))
        self.async_write_ha_state()

    def _apply(self, props: dict) -> None:
        if PROP_FAN_BUZZER in props:
            try:
                self._is_on = bool(int(props[PROP_FAN_BUZZER]))
            except (TypeError, ValueError):
                _LOGGER.debug(
                    "AigoSmart: non-numeric property value for %s",
                    self._iot_id,
                )

    async def async_turn_on(self, **kwargs: Any) -> None:
        prev = self._is_on
        self._is_on = True
        self.async_write_ha_state()
        if self._commander is not None:
            await self._commander.async_send({PROP_FAN_BUZZER: 1})
        else:
            try:
                await self.hass.async_add_executor_job(
                    self._coordinator.client.set_properties,
                    self._iot_id, {PROP_FAN_BUZZER: 1},
                )
            except Exception as exc:
                _LOGGER.warning("AigoSmart buzzer turn_on failed for %s: %s",
                                 self._iot_id, exc)
                self._is_on = prev
                self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        prev = self._is_on
        self._is_on = False
        self.async_write_ha_state()
        if self._commander is not None:
            await self._commander.async_send({PROP_FAN_BUZZER: 0})
        else:
            try:
                await self.hass.async_add_executor_job(
                    self._coordinator.client.set_properties,
                    self._iot_id, {PROP_FAN_BUZZER: 0},
                )
            except Exception as exc:
                _LOGGER.warning("AigoSmart buzzer turn_off failed for %s: %s",
                                self._iot_id, exc)
                self._is_on = prev
                self.async_write_ha_state()

    async def async_will_remove_from_hass(self) -> None:
        """Flush any pending local-first writes before removal."""
        if self._commander is not None:
            await self._commander.async_flush()
        await super().async_will_remove_from_hass()
