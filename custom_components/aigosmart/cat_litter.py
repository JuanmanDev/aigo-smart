"""Cat litter box entities.

Confirmed on Aigosmart smart cat litter box, productKey a10e9XKy2d2,
category CatLitter (diagnostics mailed with the support request). The TSL
names every control; labels below are the English of those Chinese names.

  mode          1 automatic / 2 scheduled / 3 soft stool
  autoDelay     minutes to wait after the cat leaves before cleaning (1-15)
  dnd           do-not-disturb window (BeginHour/Minute, EndHour/Minute)
  dndSwitch     0 off / 1 on
  childlock     keypad lock
  led           0 off / 1 always on / 2 follow do-not-disturb
  language      spoken language (0 English ... 8 Danish)
  planClean     up to 10 scheduled cleans: Switch, Hour, Minute
  status        0 idle, 1-6 a clean is running, 7-8 paused for a cat, 9 paused
  fault         0 ok, 1 motor stalled, 2 bin overweight, 3 bucket missing,
                4 encoder fault
  toiletDay     visits today
  toiletRecord  last visit: timestamp, duration (s), weight1 cat (g),
                weight2 waste (g), petid
  cleanRecord   last clean: timestamp, cleanmode 1-6
  weight        current pet weight (petid, weight g)
  replaceTime   unix time the litter was last replaced
  wifiInfo      ssid + rssi

Services: oneKey 1 clean now / 2 empty litter / 3 level litter,
devwtRst reset the weight baseline, horCab level calibration,
clearData wipe the statistics. awss_test is never exposed.

Entities appear once the property is in the snapshot or the TSL lists it, so
a different litter-box model keeps only the controls it actually has.
Scheduled-clean rows appear for each planClean entry. The
aigosmart.set_clean_plan action replaces the whole list (an empty list
clears it). Visit and Clean events fire for new records only, never for the
history already stored when Home Assistant starts.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, time, timezone
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.components.button import ButtonEntity
from homeassistant.components.event import EventEntity
from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.components.select import SelectEntity
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.components.switch import SwitchEntity
from homeassistant.components.time import TimeEntity
from homeassistant.const import (
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    EntityCategory,
    UnitOfMass,
    UnitOfTime,
)
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .color_model import normalize_tsl
from .commander import get_commander
from .const import DOMAIN
from .coordinator import EVENT_DEVICES_CHANGED, AigoDataUpdateCoordinator
from .helpers import is_cat_litter_device
from .pet import tsl_int_range, tsl_property, tsl_writable

_LOGGER = logging.getLogger(__name__)

MODES = {1: "Automatic", 2: "Scheduled", 3: "Soft stool"}
LED_MODES = {0: "Off", 1: "On", 2: "With do not disturb"}
LANGUAGES = {
    0: "English", 1: "French", 2: "Italian", 3: "Spanish", 4: "German",
    5: "Dutch", 6: "Polish", 7: "Portuguese", 8: "Danish",
}
STATUS_NAMES = {
    0: "idle",
    1: "cleaning_automatic",
    2: "cleaning_scheduled",
    3: "cleaning_soft_stool",
    4: "cleaning",
    5: "emptying",
    6: "levelling",
    7: "paused_cat_nearby",
    8: "paused_cat_inside",
    9: "paused",
}
FAULT_NAMES = {
    0: "ok",
    1: "motor_stalled",
    2: "bin_overweight",
    3: "bucket_missing",
    4: "encoder_fault",
}
CLEAN_MODES = {
    1: "automatic",
    2: "scheduled",
    3: "soft_stool",
    4: "manual",
    5: "empty",
    6: "level",
}
RUNNING_STATUS = frozenset(range(1, 7))
CAT_PRESENT_STATUS = frozenset((7, 8))
MAX_CLEAN_SLOTS = 10


def tsl_has_service(tsl: Any, identifier: str) -> bool:
    for service in normalize_tsl(tsl).get("services") or []:
        if isinstance(service, dict) and service.get("identifier") == identifier:
            return True
    return False


def _int_value(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _clock(raw: dict, key: str) -> int:
    value = _int_value(raw.get(key, 0))
    return 0 if value is None else value


def _field(item: dict, *names: str) -> Any:
    for name in names:
        if name in item:
            return item[name]
    return None


def _put_field(item: dict, value: Any, *names: str) -> None:
    present = [name for name in names if name in item]
    for name in present or (names[0],):
        item[name] = value


def _enabled(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() not in ("0", "false", "off")
    return bool(value)


def _as_plan(raw: Any) -> list | None:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return None
    return raw if isinstance(raw, list) else None


def parse_clean_plan(raw: Any) -> list[dict[str, Any]]:
    """planClean entries that have a usable hour and minute, in device order."""
    items = _as_plan(raw)
    if items is None:
        return []
    slots: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        hour = _int_value(_field(item, "Hour", "hour"))
        minute = _int_value(_field(item, "Minute", "minute"))
        if hour is None or minute is None:
            continue
        if hour == 24:
            hour = 0
        if minute == 60:
            minute = 0
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            continue
        switch = _field(item, "Switch", "switch", "enabled")
        slots.append({
            "time": f"{hour:02d}:{minute:02d}",
            "hour": hour,
            "minute": minute,
            "enabled": True if switch is None else _enabled(switch),
        })
    return slots


def edit_clean_plan(raw: Any, index: int, *, hour: int | None = None,
                    minute: int | None = None,
                    enabled: bool | None = None) -> list | None:
    """Change one scheduled clean. None if that row does not exist.

    Other rows stay as the device sent them. ``index`` counts the rows
    parse_clean_plan returns.
    """
    items = _as_plan(raw)
    if items is None:
        return None
    items = [dict(item) if isinstance(item, dict) else item for item in items]
    seen = -1
    for pos, item in enumerate(items):
        if not isinstance(item, dict) or not parse_clean_plan([item]):
            continue
        seen += 1
        if seen != index:
            continue
        if hour is not None:
            _put_field(item, int(hour), "Hour", "hour")
        if minute is not None:
            _put_field(item, int(minute), "Minute", "minute")
        if enabled is not None:
            _put_field(item, 1 if enabled else 0, "Switch", "switch")
        items[pos] = item
        return items
    return None


def build_clean_plan(slots: list[dict[str, Any]]) -> list[dict[str, int]]:
    """planClean payload for [{"time": time, "enabled": bool}], earliest first."""
    ordered = sorted(slots, key=lambda slot: (slot["time"].hour, slot["time"].minute))
    return [
        {
            "Switch": 1 if slot.get("enabled", True) else 0,
            "Hour": slot["time"].hour,
            "Minute": slot["time"].minute,
        }
        for slot in ordered
    ]


def _unix_datetime(value: Any) -> datetime | None:
    stamp = _int_value(value)
    if stamp is None or stamp <= 0:
        return None
    try:
        return datetime.fromtimestamp(stamp, timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None


def _record_int(props: dict, prop: str, *fields: str) -> int | None:
    record = props.get(prop)
    if not isinstance(record, dict):
        return None
    return _int_value(_field(record, *fields))


# --------------------------------------------------------------- base entity --

class LitterEntity(CoordinatorEntity):
    """Common base: device info, availability, optimistic property writes."""

    _attr_has_entity_name = True
    _prop: str = ""
    _props: tuple[str, ...] = ()
    _writes = False
    _default_name = "Aigo cat litter box"

    def __init__(self, coordinator: AigoDataUpdateCoordinator, dev: dict,
                 state: dict | None) -> None:
        super().__init__(coordinator)
        self._coordinator = coordinator
        self._iot_id = dev.get("iotId", "")
        self._product_key = dev.get("productKey", "")
        props = coordinator.props.get(self._iot_id, {})
        self._prop = next((name for name in self.identifiers() if name in props),
                          self.identifiers()[0])
        self._attr_unique_id = f"{self._iot_id}_litter_{self.key()}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._iot_id)},
            name=dev.get("nickName") or dev.get("deviceName") or self._default_name,
            manufacturer="Aigostar",
            model=dev.get("productName") or dev.get("productKey") or "cat litter box",
        )
        self._available = coordinator.is_device_online(self._iot_id)
        self._commander = get_commander(state, self._iot_id) if state else None
        self._apply(props)

    @classmethod
    def identifiers(cls) -> tuple[str, ...]:
        return cls._props or (cls._prop,)

    @classmethod
    def wanted(cls, props: dict, tsl: dict) -> bool:
        known = any(
            name in props or tsl_property(tsl, name) is not None
            for name in cls.identifiers())
        if not known:
            return False
        if cls._writes and tsl_writable(tsl, cls.identifiers()[0]) is False:
            return False
        return True

    @classmethod
    def key(cls) -> str:
        return cls.identifiers()[0]

    @property
    def available(self) -> bool:
        return self._available and self.coordinator.last_update_success

    @callback
    def _handle_coordinator_update(self) -> None:
        props = self._coordinator.props.get(self._iot_id, {})
        self._available = self._coordinator.is_device_online(self._iot_id)
        if props and not (self._commander and self._commander.in_skip()):
            self._apply(props)
        self.async_write_ha_state()

    def _apply(self, props: dict) -> None:
        raise NotImplementedError

    async def _async_write_items(self, items: dict[str, Any]) -> None:
        self._coordinator.async_set_optimistic_props(
            self._iot_id, items, hold_duration=5.0)
        self._apply(self._coordinator.props.get(self._iot_id, {}))
        self.async_write_ha_state()
        if self._commander is not None:
            await self._commander.async_send(items)
            return
        try:
            await self.hass.async_add_executor_job(
                self._coordinator.client.set_properties, self._iot_id, items)
        except Exception as exc:
            _LOGGER.warning("AigoSmart litter box write %s failed for %s: %s",
                            items, self._iot_id, exc)
            self._coordinator.clear_optimistic_props(self._iot_id)
            await self._coordinator.async_request_refresh()

    async def _async_invoke(self, identifier: str, args: dict[str, Any]) -> None:
        _LOGGER.info("AigoSmart litter box %s on %s: %s", identifier, self._iot_id, args)
        await self.hass.async_add_executor_job(
            self._coordinator.client.invoke_service, self._iot_id, identifier, args)
        await self._coordinator.async_refresh_device(self._iot_id)

    async def async_will_remove_from_hass(self) -> None:
        if self._commander is not None:
            await self._commander.async_flush()
        await super().async_will_remove_from_hass()


def _limit_options(entity: LitterEntity, mapping: dict[int, str]) -> None:
    """Drop select options the device TSL does not list."""
    prop = tsl_property(
        entity._coordinator.tsl_models.get(entity._product_key) or {}, entity._prop)
    specs = ((prop or {}).get("dataType") or {}).get("specs")
    if not isinstance(specs, dict) or not specs:
        return
    allowed = []
    for key in specs:
        value = _int_value(key)
        label = mapping.get(value) if value is not None else None
        if label and label not in allowed:
            allowed.append(label)
    if allowed:
        entity._attr_options = allowed


# ------------------------------------------------------------------ switches --

class _LitterSwitch(LitterEntity, SwitchEntity):
    _is_on = False
    _writes = True

    @property
    def is_on(self) -> bool:
        return self._is_on

    def _apply(self, props: dict) -> None:
        value = _int_value(props.get(self._prop)) if self._prop in props else None
        if value is not None:
            self._is_on = bool(value)

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._async_write_items({self._prop: 1})

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._async_write_items({self._prop: 0})


class DoNotDisturbSwitch(_LitterSwitch):
    _prop = "dndSwitch"
    _attr_name = "Do not disturb"
    _attr_icon = "mdi:bell-off"


class ChildLockSwitch(_LitterSwitch):
    _prop = "childlock"
    _attr_name = "Child lock"
    _attr_icon = "mdi:lock"


# ------------------------------------------------------------------- selects --

class _LitterSelect(LitterEntity, SelectEntity):
    _mapping: dict[int, str] = {}
    _writes = True
    _current: str | None = None

    def __init__(self, coordinator, dev, state) -> None:
        super().__init__(coordinator, dev, state)
        _limit_options(self, self._mapping)

    @property
    def current_option(self) -> str | None:
        return self._current

    def _apply(self, props: dict) -> None:
        if self._prop not in props:
            return
        value = _int_value(props.get(self._prop))
        if value is None:
            return
        self._current = self._mapping.get(value)
        if self._current is None:
            _LOGGER.debug("AigoSmart: unknown %s value %s for %s",
                          self._prop, value, self._iot_id)

    async def async_select_option(self, option: str) -> None:
        for value, label in self._mapping.items():
            if label == option:
                await self._async_write_items({self._prop: value})
                return


class LitterMode(_LitterSelect):
    _prop = "mode"
    _attr_name = "Mode"
    _attr_icon = "mdi:broom"
    _mapping = MODES
    _attr_options = list(MODES.values())


class LitterLight(_LitterSelect):
    _prop = "led"
    _attr_name = "Indicator light"
    _attr_icon = "mdi:led-on"
    _attr_entity_category = EntityCategory.CONFIG
    _mapping = LED_MODES
    _attr_options = list(LED_MODES.values())


class LitterLanguage(_LitterSelect):
    _prop = "language"
    _attr_name = "Voice language"
    _attr_icon = "mdi:translate"
    _attr_entity_category = EntityCategory.CONFIG
    _mapping = LANGUAGES
    _attr_options = list(LANGUAGES.values())


# -------------------------------------------------------------------- number --

class CleanDelayNumber(LitterEntity, NumberEntity):
    """Minutes to wait after the cat leaves before an automatic clean."""

    _prop = "autoDelay"
    _writes = True
    _attr_name = "Clean delay"
    _attr_icon = "mdi:timer-sand"
    _attr_mode = NumberMode.BOX
    _attr_native_step = 1
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _value: int | None = None

    def __init__(self, coordinator, dev, state) -> None:
        tsl = coordinator.tsl_models.get(dev.get("productKey", "")) or {}
        self._attr_native_min_value, self._attr_native_max_value = tsl_int_range(
            tsl, "autoDelay", (1, 15))
        super().__init__(coordinator, dev, state)

    @property
    def native_value(self) -> int | None:
        return self._value

    def _apply(self, props: dict) -> None:
        if self._prop in props:
            self._value = _int_value(props.get(self._prop))

    async def async_set_native_value(self, value: float) -> None:
        await self._async_write_items({self._prop: int(value)})


# ---------------------------------------------------------------------- time --

class _DndTime(LitterEntity, TimeEntity):
    _prop = "dnd"
    _writes = True
    _fields: tuple[str, str] = ("BeginHour", "BeginMinute")
    _when: time | None = None

    @property
    def native_value(self) -> time | None:
        return self._when

    def _apply(self, props: dict) -> None:
        raw = props.get("dnd")
        if not isinstance(raw, dict):
            return
        hour = _clock(raw, self._fields[0]) % 24
        minute = min(_clock(raw, self._fields[1]), 59)
        self._when = time(hour, minute)

    async def async_set_value(self, value: time) -> None:
        raw = self._coordinator.props.get(self._iot_id, {}).get("dnd")
        base = raw if isinstance(raw, dict) else {}
        payload = {
            "BeginHour": _clock(base, "BeginHour"),
            "BeginMinute": _clock(base, "BeginMinute"),
            "EndHour": _clock(base, "EndHour"),
            "EndMinute": _clock(base, "EndMinute"),
        }
        payload[self._fields[0]] = value.hour
        payload[self._fields[1]] = value.minute
        await self._async_write_items({"dnd": payload})


class DoNotDisturbStart(_DndTime):
    _fields = ("BeginHour", "BeginMinute")
    _attr_name = "Do not disturb start"
    _attr_icon = "mdi:clock-start"

    @classmethod
    def key(cls) -> str:
        return "dnd_start"


class DoNotDisturbEnd(_DndTime):
    _fields = ("EndHour", "EndMinute")
    _attr_name = "Do not disturb end"
    _attr_icon = "mdi:clock-end"

    @classmethod
    def key(cls) -> str:
        return "dnd_end"


# ------------------------------------------------------------------- sensors --

class _CodeSensor(LitterEntity, SensorEntity):
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _names: dict[int, str] = {}
    _value: int | None = None

    @property
    def native_value(self) -> str | int | None:
        if self._value is None:
            return None
        return self._names.get(self._value, self._value)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {} if self._value is None else {"code": self._value}

    def _apply(self, props: dict) -> None:
        if self._prop in props:
            self._value = _int_value(props.get(self._prop))


class LitterStatus(_CodeSensor):
    _prop = "status"
    _attr_name = "Status"
    _attr_icon = "mdi:broom"
    _attr_entity_category = None
    _names = STATUS_NAMES


class LitterFault(_CodeSensor):
    _prop = "fault"
    _attr_name = "Fault"
    _attr_icon = "mdi:alert-circle-outline"
    _names = FAULT_NAMES


class _IntSensor(LitterEntity, SensorEntity):
    _value: int | None = None

    @property
    def native_value(self) -> int | None:
        return self._value

    def _read(self, props: dict) -> int | None:
        if self._prop not in props:
            return self._value
        return _int_value(props.get(self._prop))

    def _apply(self, props: dict) -> None:
        self._value = self._read(props)


class VisitsToday(_IntSensor):
    _prop = "toiletDay"
    _attr_name = "Visits today"
    _attr_icon = "mdi:counter"
    _attr_state_class = SensorStateClass.MEASUREMENT


class _RecordIntSensor(_IntSensor):
    _record = "toiletRecord"
    _field_names: tuple[str, ...] = ()

    @classmethod
    def identifiers(cls) -> tuple[str, ...]:
        return (cls._record,)

    @classmethod
    def key(cls) -> str:
        return f"{cls._record}_{cls._field_names[0]}"

    def _read(self, props: dict) -> int | None:
        if self._record not in props:
            return self._value
        return _record_int(props, self._record, *self._field_names)


class VisitDuration(_RecordIntSensor):
    _field_names = ("duration",)
    _attr_name = "Visit duration"
    _attr_icon = "mdi:timer-outline"
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS
    _attr_state_class = SensorStateClass.MEASUREMENT


class _WeightSensor(_RecordIntSensor):
    _attr_device_class = SensorDeviceClass.WEIGHT
    _attr_native_unit_of_measurement = UnitOfMass.GRAMS
    _attr_state_class = SensorStateClass.MEASUREMENT


class CatWeight(_WeightSensor):
    _field_names = ("weight1", "weight")
    _attr_name = "Cat weight"
    _attr_icon = "mdi:cat"


class WasteWeight(_WeightSensor):
    _field_names = ("weight2",)
    _attr_name = "Waste weight"
    _attr_icon = "mdi:weight-gram"


class PetWeight(_WeightSensor):
    """Current pet weight (the ``weight`` struct, separate from the last visit)."""

    _record = "weight"
    _field_names = ("weight",)
    _attr_name = "Pet weight"
    _attr_icon = "mdi:scale"


class _TimestampSensor(LitterEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _record = "toiletRecord"
    _when: datetime | None = None

    @classmethod
    def identifiers(cls) -> tuple[str, ...]:
        return (cls._record,)

    @classmethod
    def key(cls) -> str:
        return f"{cls._record}_time"

    @property
    def native_value(self) -> datetime | None:
        return self._when

    def _apply(self, props: dict) -> None:
        record = props.get(self._record)
        if isinstance(record, dict) and "timestamp" in record:
            self._when = _unix_datetime(record.get("timestamp"))


class LastVisit(_TimestampSensor):
    _attr_name = "Last visit"
    _attr_icon = "mdi:history"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        props = self._coordinator.props.get(self._iot_id, {})
        record = props.get("toiletRecord")
        if not isinstance(record, dict):
            return {}
        return {
            "duration_s": _int_value(record.get("duration")),
            "cat_weight_g": _int_value(record.get("weight1")),
            "waste_weight_g": _int_value(record.get("weight2")),
            "pet_id": _int_value(record.get("petid")),
        }


class LastClean(_TimestampSensor):
    _record = "cleanRecord"
    _attr_name = "Last clean"
    _attr_icon = "mdi:broom"


class LastCleanMode(_CodeSensor):
    _prop = "cleanRecord"
    _attr_name = "Last clean mode"
    _attr_icon = "mdi:broom"
    _attr_entity_category = None
    _names = CLEAN_MODES

    @classmethod
    def key(cls) -> str:
        return "cleanRecord_mode"

    def _apply(self, props: dict) -> None:
        if "cleanRecord" not in props:
            return
        self._value = _record_int(props, "cleanRecord", "cleanmode")


class LitterReplaced(_TimestampSensor):
    _record = "replaceTime"
    _attr_name = "Litter replaced"
    _attr_icon = "mdi:calendar-refresh"

    @classmethod
    def identifiers(cls) -> tuple[str, ...]:
        return ("replaceTime",)

    @classmethod
    def key(cls) -> str:
        return "replaceTime"

    def _apply(self, props: dict) -> None:
        if "replaceTime" in props:
            self._when = _unix_datetime(props.get("replaceTime"))


class WifiSignal(_IntSensor):
    _prop = "wifiInfo"
    _attr_name = "Wi-Fi signal"
    _attr_icon = "mdi:wifi"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_device_class = SensorDeviceClass.SIGNAL_STRENGTH
    _attr_native_unit_of_measurement = SIGNAL_STRENGTH_DECIBELS_MILLIWATT
    _attr_state_class = SensorStateClass.MEASUREMENT

    @classmethod
    def key(cls) -> str:
        return "wifi_rssi"

    def _read(self, props: dict) -> int | None:
        info = props.get("wifiInfo")
        if not isinstance(info, dict) or "rssi" not in info:
            return self._value
        return _int_value(info.get("rssi"))


class CleanSchedule(LitterEntity, SensorEntity):
    _prop = "planClean"
    _attr_name = "Clean schedule"
    _attr_icon = "mdi:calendar-clock"
    _slots: list[dict[str, Any]] = []

    @property
    def native_value(self) -> str:
        enabled = [slot["time"] for slot in self._slots if slot["enabled"]]
        return ", ".join(enabled) if enabled else "none"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"slots": self._slots}

    def _apply(self, props: dict) -> None:
        if "planClean" in props:
            self._slots = parse_clean_plan(props.get("planClean"))


# ------------------------------------------------------------ binary sensors --

class _LitterAlert(LitterEntity, BinarySensorEntity):
    _on: bool | None = None
    _key = ""

    @classmethod
    def key(cls) -> str:
        return cls._key

    @property
    def is_on(self) -> bool | None:
        return self._on

    def _test(self, props: dict) -> bool | None:
        raise NotImplementedError

    def _apply(self, props: dict) -> None:
        value = self._test(props)
        if value is not None:
            self._on = value


class LitterProblem(_LitterAlert):
    _prop = "fault"
    _key = "problem"
    _attr_name = "Problem"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_icon = "mdi:alert-circle-outline"

    def _test(self, props: dict) -> bool | None:
        if "fault" not in props:
            return None
        code = _int_value(props.get("fault"))
        return None if code is None else code != 0


class LitterCleaning(_LitterAlert):
    _prop = "status"
    _key = "cleaning"
    _attr_name = "Cleaning"
    _attr_device_class = BinarySensorDeviceClass.RUNNING
    _attr_icon = "mdi:broom"

    def _test(self, props: dict) -> bool | None:
        if "status" not in props:
            return None
        code = _int_value(props.get("status"))
        return None if code is None else code in RUNNING_STATUS


class LitterCatInside(_LitterAlert):
    _prop = "status"
    _key = "cat_inside"
    _attr_name = "Cat inside"
    _attr_device_class = BinarySensorDeviceClass.OCCUPANCY
    _attr_icon = "mdi:cat"

    def _test(self, props: dict) -> bool | None:
        if "status" not in props:
            return None
        code = _int_value(props.get("status"))
        return None if code is None else code in CAT_PRESENT_STATUS


# ------------------------------------------------------------------- buttons --

class _ServiceButton(LitterEntity, ButtonEntity):
    _service = ""
    _args: dict[str, Any] = {}
    _key = ""

    @classmethod
    def identifiers(cls) -> tuple[str, ...]:
        return (cls._service,)

    @classmethod
    def key(cls) -> str:
        return cls._key

    @classmethod
    def wanted(cls, props: dict, tsl: dict) -> bool:
        return tsl_has_service(tsl, cls._service)

    def _apply(self, props: dict) -> None:
        return None

    async def async_press(self) -> None:
        await self._async_invoke(self._service, dict(self._args))


class CleanNowButton(_ServiceButton):
    _service = "oneKey"
    _args = {"oneKey": 1}
    _key = "oneKey_clean"
    _attr_name = "Clean now"
    _attr_icon = "mdi:broom"


class EmptyLitterButton(_ServiceButton):
    _service = "oneKey"
    _args = {"oneKey": 2}
    _key = "oneKey_empty"
    _attr_name = "Empty litter"
    _attr_icon = "mdi:tray-arrow-down"


class LevelLitterButton(_ServiceButton):
    _service = "oneKey"
    _args = {"oneKey": 3}
    _key = "oneKey_level"
    _attr_name = "Level litter"
    _attr_icon = "mdi:texture-box"


class ResetWeightButton(_ServiceButton):
    _service = "devwtRst"
    _key = "devwtRst"
    _attr_name = "Reset weight"
    _attr_icon = "mdi:scale-balance"
    _attr_entity_category = EntityCategory.CONFIG


class CalibrateButton(_ServiceButton):
    _service = "horCab"
    _key = "horCab"
    _attr_name = "Calibrate"
    _attr_icon = "mdi:spirit-level"
    _attr_entity_category = EntityCategory.CONFIG


class ClearStatisticsButton(_ServiceButton):
    _service = "clearData"
    _key = "clearData"
    _attr_name = "Clear statistics"
    _attr_icon = "mdi:eraser"
    _attr_entity_category = EntityCategory.CONFIG


class MarkLitterReplacedButton(LitterEntity, ButtonEntity):
    """Write the current time to replaceTime (the app's litter-changed action)."""

    _prop = "replaceTime"
    _writes = True
    _attr_name = "Mark litter replaced"
    _attr_icon = "mdi:calendar-refresh"
    _attr_entity_category = EntityCategory.CONFIG

    @classmethod
    def key(cls) -> str:
        return "replaceTime_button"

    def _apply(self, props: dict) -> None:
        return None

    async def async_press(self) -> None:
        await self._async_write_items({"replaceTime": int(datetime.now(timezone.utc).timestamp())})


# -------------------------------------------------------------------- events --

class _RecordEvent(LitterEntity, EventEntity):
    _record = "toiletRecord"
    _seen: int | None = None

    @classmethod
    def identifiers(cls) -> tuple[str, ...]:
        return (cls._record,)

    @classmethod
    def key(cls) -> str:
        return f"{cls._record}_event"

    def _event_type(self, record: dict) -> str:
        raise NotImplementedError

    def _attributes(self, record: dict, when: datetime) -> dict[str, Any]:
        raise NotImplementedError

    def _apply(self, props: dict) -> None:
        record = props.get(self._record)
        if not isinstance(record, dict):
            return
        stamp = _int_value(record.get("timestamp"))
        if stamp is None or stamp <= 0:
            return
        if self._seen is None:
            self._seen = stamp
            return
        if stamp <= self._seen:
            return
        self._seen = stamp
        when = _unix_datetime(stamp)
        if when is None:
            return
        self._trigger_event(self._event_type(record), self._attributes(record, when))
        if getattr(self, "hass", None) is not None:
            self.async_write_ha_state()


class VisitEvent(_RecordEvent):
    _attr_name = "Visit"
    _attr_icon = "mdi:cat"
    _attr_event_types = ["visit"]

    def _event_type(self, record: dict) -> str:
        return "visit"

    def _attributes(self, record: dict, when: datetime) -> dict[str, Any]:
        return {
            "visited_at": when.isoformat(),
            "duration_s": _int_value(record.get("duration")),
            "cat_weight_g": _int_value(record.get("weight1")),
            "waste_weight_g": _int_value(record.get("weight2")),
            "pet_id": _int_value(record.get("petid")),
        }


class CleanEvent(_RecordEvent):
    _record = "cleanRecord"
    _attr_name = "Clean"
    _attr_icon = "mdi:broom"
    _attr_event_types = ["clean"]

    def _event_type(self, record: dict) -> str:
        return "clean"

    def _attributes(self, record: dict, when: datetime) -> dict[str, Any]:
        mode = _int_value(record.get("cleanmode"))
        return {
            "cleaned_at": when.isoformat(),
            "mode": CLEAN_MODES.get(mode, mode) if mode is not None else None,
        }


# ------------------------------------------------------------ clean schedule --

class _CleanSlot(LitterEntity):
    _prop = "planClean"
    _writes = True
    _kind = ""
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator, dev, state, index: int) -> None:
        self._index = index
        self._slot: dict[str, Any] | None = None
        super().__init__(coordinator, dev, state)
        suffix = f"_{self._kind}" if self._kind else ""
        self._attr_unique_id = f"{self._iot_id}_litter_planClean_{index + 1}{suffix}"
        label = f"Clean {index + 1}"
        self._attr_name = f"{label} {self._kind}" if self._kind else label

    @classmethod
    def slot_key(cls, index: int) -> str:
        return f"planClean_{index + 1}_{cls._kind or 'enabled'}"

    @property
    def available(self) -> bool:
        return super().available and self._slot is not None

    def _apply(self, props: dict) -> None:
        if "planClean" not in props:
            return
        slots = parse_clean_plan(props.get("planClean"))
        self._slot = slots[self._index] if self._index < len(slots) else None

    async def _async_edit(self, **changes: Any) -> None:
        raw = self._coordinator.props.get(self._iot_id, {}).get("planClean")
        updated = edit_clean_plan(raw, self._index, **changes)
        if updated is None:
            _LOGGER.warning("AigoSmart: clean %d no longer exists on %s",
                            self._index + 1, self._iot_id)
            return
        await self._async_write_items({"planClean": updated})


class CleanSlotSwitch(_CleanSlot, SwitchEntity):
    _attr_icon = "mdi:calendar-clock"

    @property
    def is_on(self) -> bool | None:
        return None if self._slot is None else self._slot["enabled"]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {} if self._slot is None else {"time": self._slot["time"]}

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._async_edit(enabled=True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._async_edit(enabled=False)


class CleanSlotTime(_CleanSlot, TimeEntity):
    _kind = "time"
    _attr_icon = "mdi:clock-outline"

    @property
    def native_value(self) -> time | None:
        if self._slot is None:
            return None
        return time(self._slot["hour"], self._slot["minute"])

    async def async_set_value(self, value: time) -> None:
        await self._async_edit(hour=value.hour, minute=value.minute)


SLOT_ENTITIES: dict[str, type[_CleanSlot]] = {
    "switch": CleanSlotSwitch,
    "time": CleanSlotTime,
}


# ------------------------------------------------------------------- factory --

LITTER_ENTITIES: dict[str, tuple[type[LitterEntity], ...]] = {
    "binary_sensor": (LitterProblem, LitterCleaning, LitterCatInside),
    "button": (CleanNowButton, EmptyLitterButton, LevelLitterButton,
               ResetWeightButton, CalibrateButton, ClearStatisticsButton,
               MarkLitterReplacedButton),
    "event": (VisitEvent, CleanEvent),
    "number": (CleanDelayNumber,),
    "select": (LitterMode, LitterLight, LitterLanguage),
    "sensor": (LitterStatus, LitterFault, VisitsToday, VisitDuration, CatWeight,
               WasteWeight, PetWeight, LastVisit, LastClean, LastCleanMode,
               LitterReplaced, WifiSignal, CleanSchedule),
    "switch": (DoNotDisturbSwitch, ChildLockSwitch),
    "time": (DoNotDisturbStart, DoNotDisturbEnd),
}


def _make_slot_entities(platform: str, coordinator, dev: dict, state, props: dict,
                        tsl: dict, known: set) -> list:
    cls = SLOT_ENTITIES.get(platform)
    if cls is None or "planClean" not in props:
        return []
    if tsl_writable(tsl, "planClean") is False:
        return []
    out = []
    iot_id = dev.get("iotId", "")
    for index in range(len(parse_clean_plan(props.get("planClean")))):
        key = f"{iot_id}_litter_{cls.slot_key(index)}_{platform}"
        if key in known:
            continue
        known.add(key)
        out.append(cls(coordinator, dev, state, index))
    return out


def make_cat_litter_entities(platform: str, coordinator: AigoDataUpdateCoordinator,
                             state: dict | None, pk_catalog: dict, known: set) -> list:
    """Build not-yet-created litter-box entities for one platform."""
    out: list = []
    for dev in coordinator.devices:
        iot_id = dev.get("iotId", "")
        if not iot_id or not is_cat_litter_device(dev, pk_catalog):
            continue
        props = coordinator.props.get(iot_id, {})
        tsl = coordinator.tsl_models.get(dev.get("productKey", "")) or {}
        for cls in LITTER_ENTITIES.get(platform, ()):
            key = f"{iot_id}_litter_{cls.key()}_{platform}"
            if key in known or not cls.wanted(props, tsl):
                continue
            known.add(key)
            out.append(cls(coordinator, dev, state))
        out.extend(_make_slot_entities(platform, coordinator, dev, state, props, tsl, known))
    return out


def setup_cat_litter_platform(hass, entry, state: dict, platform: str,
                              async_add_entities) -> None:
    """Add litter-box entities now and whenever new devices or properties appear."""
    coordinator: AigoDataUpdateCoordinator = state["coordinator"]
    registry = state["registry"]
    pk_catalog: dict = state.get("pk_catalog", {})
    registry.register(platform)

    @callback
    def _async_add(*_args) -> None:
        new = make_cat_litter_entities(platform, coordinator, state, pk_catalog,
                                       registry._known[platform])
        if new:
            async_add_entities(new)
        _async_request_tsl()

    @callback
    def _async_request_tsl() -> None:
        requested: set[str] = state.setdefault("litter_tsl_requested", set())
        for dev in coordinator.devices:
            pk, iot_id = dev.get("productKey", ""), dev.get("iotId", "")
            if not pk or not iot_id or pk in requested or pk in coordinator.tsl_models:
                continue
            if not is_cat_litter_device(dev, pk_catalog):
                continue
            requested.add(pk)
            hass.async_create_task(_async_fetch_tsl(pk, iot_id))

    async def _async_fetch_tsl(pk: str, iot_id: str) -> None:
        tsl = await coordinator.async_get_tsl(pk, iot_id)
        if not tsl:
            state.get("litter_tsl_requested", set()).discard(pk)
            return
        new = make_cat_litter_entities(platform, coordinator, state, pk_catalog,
                                       registry._known[platform])
        if new:
            async_add_entities(new)

    _async_add()
    entry.async_on_unload(hass.bus.async_listen(EVENT_DEVICES_CHANGED, _async_add))
    entry.async_on_unload(coordinator.async_add_listener(_async_add))
