"""Climate platform for AigoSmart ACs/heaters/dehumidifiers."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from homeassistant.components.climate import (
    ATTR_TEMPERATURE,
    ClimateEntity,
    ClimateEntityFeature,
    HVACMode,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfTemperature
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .color_model import normalize_tsl
from .commander import get_commander
from .const import DOMAIN
from .coordinator import EVENT_DEVICES_CHANGED, AigoDataUpdateCoordinator
from .discovery import DeviceRegistry, platform_for_device

_LOGGER = logging.getLogger(__name__)

PROP_POWER = "powerstate"
PROP_TARGET_T = "targetTemperature"
PROP_CURRENT_T = "CuTemperature"
PROP_MODE = "mode"

# Electric heaters and oil radiators heat while powered. Their `mode` property
# is an operating preset (Normal / ECO / Defrost), not an HVAC mode.
_HEATER_MARKERS = ("heater", "oil-filledradiator", "oilfilledradiator")

# Display order when these names are present. Other TSL labels keep enum order.
_PRESET_DISPLAY_ORDER = ("Normal", "ECO", "Defrost")

# TSL enum text (Chinese, as shipped by the app) -> Home Assistant preset name.
# ASCII labels that are not listed here are used as-is. Labels that name an
# HVAC mode (cool / heat / fan) are not presets; see _presets_from_tsl.
_PRESET_LABELS = {
    "除霜": "Defrost",
    "除霜模式": "Defrost",
    "defrost": "Defrost",
    "eco模式": "ECO",
    "eco mode": "ECO",
    "eco": "ECO",
    "正常模式": "Normal",
    "正常": "Normal",
    "normal": "Normal",
}
_HVAC_LABELS = {
    "cool", "heat", "heating", "fan", "dry", "auto",
    "制冷", "制热", "送风", "除湿", "自动",
}


@dataclass(frozen=True)
class _HeaterProfile:
    """Temperature range and presets confirmed on a heater without its TSL."""

    min_temp: float
    max_temp: float
    step: float
    integer: bool
    presets: dict[int, str]


# Confirmed on a1SiH7M3puN (issue #14) from the device TSL: targetTemperature
# is an int, 5–50 °C, step 1; mode 1/2/3 = Defrost/ECO/Normal. Pinned so the
# controls are right even when /thing/tsl/get has not returned yet. Other
# heaters pick the same fields up from their own TSL in async_added_to_hass.
_KNOWN_HEATER_PROFILES = {
    "a1SiH7M3puN": _HeaterProfile(
        min_temp=5, max_temp=50, step=1, integer=True,
        presets={1: "Defrost", 2: "ECO", 3: "Normal"},
    ),
}

CLIMATE_CATEGORIES = ("airconditioner", "heater", "dehumidifier",
                      "oil-filledradiator", "petthermostat", "catbed")


def _whole(number: float) -> int | float:
    """Keep whole-number limits as ints, matching the historical attributes."""
    if float(number).is_integer():
        return int(number)
    return float(number)


def _preset_name(label: Any) -> str:
    text = str(label).strip()
    mapped = _PRESET_LABELS.get(text.lower()) or _PRESET_LABELS.get(text)
    if mapped:
        return mapped
    if text.isascii() and text:
        return text
    return ""


def _preset_modes_list(mapping: dict[int, str]) -> list[str]:
    names: list[str] = []
    for name in mapping.values():
        if name not in names:
            names.append(name)
    preferred = [name for name in _PRESET_DISPLAY_ORDER if name in names]
    return preferred + [name for name in names if name not in preferred]


def _temp_spec_from_tsl(tsl: Any) -> tuple[int | float, int | float, int | float, bool] | None:
    """min, max, step and 'send an int' for targetTemperature, or None."""
    for prop in normalize_tsl(tsl).get("properties", []) or []:
        if not isinstance(prop, dict) or prop.get("identifier") != PROP_TARGET_T:
            continue
        data_type = prop.get("dataType") or {}
        specs = data_type.get("specs") or {}
        if not isinstance(specs, dict):
            return None
        try:
            minimum = float(specs["min"])
            maximum = float(specs["max"])
            step = float(specs.get("step") or 1)
        except (KeyError, TypeError, ValueError):
            return None
        if maximum < minimum or step <= 0:
            return None
        return (
            _whole(minimum), _whole(maximum), _whole(step),
            str(data_type.get("type")) == "int",
        )
    return None


def _presets_from_tsl(tsl: Any) -> dict[int, str]:
    """mode enum -> preset name. Empty when the enum is missing or is HVAC."""
    for prop in normalize_tsl(tsl).get("properties", []) or []:
        if not isinstance(prop, dict) or prop.get("identifier") != PROP_MODE:
            continue
        data_type = prop.get("dataType") or {}
        if data_type.get("type") not in ("enum", "bool"):
            return {}
        specs = data_type.get("specs")
        if not isinstance(specs, dict) or not specs:
            return {}
        labels = [str(label).strip() for label in specs.values()]
        if any(label.lower() in _HVAC_LABELS or label in _HVAC_LABELS for label in labels):
            return {}
        mapping: dict[int, str] = {}
        for key, label in specs.items():
            try:
                value = int(key)
            except (TypeError, ValueError):
                continue
            name = _preset_name(label)
            if name and name not in mapping.values():
                mapping[value] = name
        return dict(sorted(mapping.items()))
    return {}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    state = hass.data[DOMAIN][entry.entry_id]
    coordinator: AigoDataUpdateCoordinator = state["coordinator"]
    registry: DeviceRegistry = state["registry"]
    pk_catalog: dict = state["pk_catalog"]
    registry.register("climate")

    def _make_entities() -> list:
        out = []
        for dev in coordinator.devices:
            iot_id = dev.get("iotId", "")
            if iot_id and iot_id not in registry._known["climate"] \
                    and platform_for_device(dev, pk_catalog) == "climate":
                out.append(AigoSmartClimate(coordinator, dev, state))
        return out

    @callback
    def _async_handle_new(*_args) -> None:
        new = _make_entities()
        if new:
            for e in new:
                registry._known["climate"].add(e._iot_id)
            async_add_entities(new)

    _async_handle_new()
    entry.async_on_unload(
        hass.bus.async_listen(EVENT_DEVICES_CHANGED, _async_handle_new))


class AigoSmartClimate(CoordinatorEntity, ClimateEntity):
    _attr_has_entity_name = True
    _attr_name = None
    _attr_min_temp = 16
    _attr_max_temp = 32
    _attr_target_temperature_step = 1
    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_hvac_modes = [HVACMode.OFF, HVACMode.COOL, HVACMode.HEAT,
                        HVACMode.FAN_ONLY, HVACMode.DRY]
    # TURN_ON / TURN_OFF: without them HA rejects climate.turn_on/turn_off
    # (same as the fans before 0.8.0)
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )

    def __init__(self, coordinator: AigoDataUpdateCoordinator, dev: dict,
                 state: dict | None = None) -> None:
        super().__init__(coordinator)
        self._coordinator = coordinator
        self._dev = dev
        self._iot_id = dev.get("iotId", "")
        self._attr_unique_id = self._iot_id
        category = (dev.get("categoryKey") or "").lower()
        self._is_dehumidifier = "dehumidifier" in category
        self._is_heater = any(marker in category for marker in _HEATER_MARKERS)
        self._temp_is_int = False
        self._mode_to_preset: dict[int, str] = {}
        self._preset_to_mode: dict[str, int] = {}
        if self._is_heater:
            # Heaters only heat. Integer degrees: the confirmed heater rejects
            # a float targetTemperature, and an int is valid for the others.
            self._attr_hvac_modes = [HVACMode.OFF, HVACMode.HEAT]
            self._temp_is_int = True
            profile = _KNOWN_HEATER_PROFILES.get(dev.get("productKey", ""))
            if profile is not None:
                self._apply_profile(profile)
        elif self._is_dehumidifier:
            self._attr_hvac_modes = [HVACMode.OFF, HVACMode.DRY]
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._iot_id)},
            name=dev.get("nickName") or dev.get("deviceName") or "Aigo climate",
            manufacturer="Aigostar",
            model=dev.get("productName") or dev.get("productKey") or "climate device",
        )
        self._hvac_mode = HVACMode.OFF
        self._current_temp = None
        self._target_temp = 24
        self._preset_mode: str | None = None
        self._available = coordinator.is_device_online(self._iot_id)
        self._commander = get_commander(state, self._iot_id) if state else None
        self._apply(coordinator.props.get(self._iot_id, {}))

    def _apply_profile(self, profile: _HeaterProfile) -> None:
        self._attr_min_temp = _whole(profile.min_temp)
        self._attr_max_temp = _whole(profile.max_temp)
        self._attr_target_temperature_step = _whole(profile.step)
        self._temp_is_int = profile.integer
        self._set_presets(profile.presets)

    def _set_presets(self, mapping: dict[int, str]) -> None:
        self._mode_to_preset = dict(mapping)
        self._preset_to_mode = {name: value for value, name in mapping.items()}
        self._attr_preset_modes = _preset_modes_list(mapping)
        self._attr_supported_features = (
            ClimateEntityFeature.TARGET_TEMPERATURE
            | ClimateEntityFeature.PRESET_MODE
            | ClimateEntityFeature.TURN_ON
            | ClimateEntityFeature.TURN_OFF
        )

    def _apply_tsl(self, tsl: Any) -> bool:
        """Take temperature limits and heater presets from the device TSL."""
        changed = False
        spec = _temp_spec_from_tsl(tsl)
        if spec is not None:
            minimum, maximum, step, is_int = spec
            if (self._attr_min_temp, self._attr_max_temp,
                    self._attr_target_temperature_step, self._temp_is_int) != (
                    minimum, maximum, step, is_int):
                self._attr_min_temp = minimum
                self._attr_max_temp = maximum
                self._attr_target_temperature_step = step
                self._temp_is_int = is_int
                changed = True
        if self._is_heater:
            presets = _presets_from_tsl(tsl)
            if presets and presets != self._mode_to_preset:
                self._set_presets(presets)
                changed = True
        return changed

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        product_key = self._dev.get("productKey", "")
        if not product_key:
            return
        # Same path as the lights: the TSL used to be fetched only when
        # someone downloaded diagnostics, so limits stayed at the AC default.
        tsl = await self._coordinator.async_get_tsl(product_key, self._iot_id)
        if tsl and self._apply_tsl(tsl):
            self._apply(self._coordinator.props.get(self._iot_id, {}))
            self.async_write_ha_state()

    @property
    def available(self) -> bool:
        # Per-device offline state AND coordinator health (expired session)
        return self._available and self.coordinator.last_update_success

    @property
    def current_temperature(self):
        return self._current_temp

    @property
    def target_temperature(self):
        return self._target_temp

    @property
    def hvac_mode(self):
        return self._hvac_mode

    @property
    def preset_mode(self) -> str | None:
        return self._preset_mode

    @callback
    def _handle_coordinator_update(self) -> None:
        props = self._coordinator.props.get(self._iot_id, {})
        self._available = self._coordinator.is_device_online(self._iot_id)
        if props and not (self._commander and self._commander.in_skip()):
            self._apply(props)
        self.async_write_ha_state()

    def _apply(self, props: dict) -> None:
        if PROP_CURRENT_T in props:
            try:
                self._current_temp = float(props[PROP_CURRENT_T])
            except (TypeError, ValueError):
                _LOGGER.debug(
                    "AigoSmart: non-numeric property value for %s",
                    self._iot_id,
                )
        if PROP_TARGET_T in props:
            try:
                self._target_temp = float(props[PROP_TARGET_T])
            except (TypeError, ValueError):
                _LOGGER.debug(
                    "AigoSmart: non-numeric property value for %s",
                    self._iot_id,
                )
        if self._mode_to_preset and PROP_MODE in props:
            try:
                self._preset_mode = self._mode_to_preset.get(int(props[PROP_MODE]))
            except (TypeError, ValueError):
                _LOGGER.debug(
                    "AigoSmart: non-numeric property value for %s",
                    self._iot_id,
                )
        if PROP_POWER in props:
            try:
                powered = int(props[PROP_POWER]) != 0
            except (TypeError, ValueError):
                _LOGGER.debug(
                    "AigoSmart: non-numeric property value for %s",
                    self._iot_id,
                )
                return
            if not powered:
                self._hvac_mode = HVACMode.OFF
            elif self._is_heater:
                self._hvac_mode = HVACMode.HEAT
            elif self._is_dehumidifier:
                self._hvac_mode = HVACMode.DRY
            else:
                self._hvac_mode = HVACMode.COOL

    def _encode_temperature(self, value: Any) -> int | float:
        number = float(value)
        number = min(float(self._attr_max_temp), max(float(self._attr_min_temp), number))
        if self._temp_is_int:
            return int(round(number))
        if number == float(value):
            return value
        return number

    async def _async_write(self, items: dict, action: str) -> None:
        self.async_write_ha_state()
        if self._commander is not None:
            await self._commander.async_send(items)
            return
        try:
            await self.hass.async_add_executor_job(
                self._coordinator.client.set_properties,
                self._iot_id, items,
            )
        except Exception as exc:
            _LOGGER.warning("AigoSmart %s failed for %s: %s",
                            action, self._iot_id, exc)
            if action == "set_hvac_mode":
                self._coordinator.mark_device_offline(self._iot_id)

    async def async_set_temperature(self, **kwargs: Any) -> None:
        if ATTR_TEMPERATURE not in kwargs:
            return
        encoded = self._encode_temperature(kwargs[ATTR_TEMPERATURE])
        self._target_temp = float(encoded)
        await self._async_write({PROP_TARGET_T: encoded}, "set_temperature")

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        if hvac_mode != HVACMode.OFF:
            if self._is_heater:
                hvac_mode = HVACMode.HEAT
            elif self._is_dehumidifier:
                hvac_mode = HVACMode.DRY
        self._hvac_mode = hvac_mode
        power = 0 if hvac_mode == HVACMode.OFF else 1
        await self._async_write({PROP_POWER: power}, "set_hvac_mode")

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        if preset_mode not in self._preset_to_mode:
            return
        self._preset_mode = preset_mode
        await self._async_write(
            {PROP_MODE: self._preset_to_mode[preset_mode]}, "set_preset_mode")

    async def async_turn_on(self) -> None:
        """Power on in the device's working mode (HEAT / DRY / COOL)."""
        if self._is_heater:
            mode = HVACMode.HEAT
        elif self._is_dehumidifier:
            mode = HVACMode.DRY
        else:
            mode = HVACMode.COOL
        await self.async_set_hvac_mode(mode)

    async def async_turn_off(self) -> None:
        await self.async_set_hvac_mode(HVACMode.OFF)

    async def async_will_remove_from_hass(self) -> None:
        """Flush any pending local-first writes before removal."""
        if self._commander is not None:
            await self._commander.async_flush()
        await super().async_will_remove_from_hass()
