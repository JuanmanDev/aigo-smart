"""Unit tests for cat litter box support (productKey a10e9XKy2d2)."""
import importlib.util
import os
import sys
import unittest
from datetime import datetime, timezone
from datetime import time as dtime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

sys.modules["voluptuous"] = MagicMock()
ha_mock = MagicMock()
ha_mock.__path__ = []
sys.modules["homeassistant"] = ha_mock
for _mod in (
    "homeassistant.config_entries", "homeassistant.core", "homeassistant.helpers",
    "homeassistant.helpers.device_registry", "homeassistant.helpers.entity_platform",
    "homeassistant.helpers.update_coordinator", "homeassistant.const",
    "homeassistant.helpers.service", "homeassistant.helpers.config_validation",
    "homeassistant.exceptions", "homeassistant.components",
    "homeassistant.components.button", "homeassistant.components.binary_sensor",
    "homeassistant.components.event", "homeassistant.components.time",
    "homeassistant.components.number", "homeassistant.components.select",
    "homeassistant.components.sensor", "homeassistant.components.switch",
    "homeassistant.util", "homeassistant.util.dt",
):
    sys.modules[_mod] = MagicMock()


class _Entity:
    def async_write_ha_state(self):
        pass

    async def async_will_remove_from_hass(self):
        pass


class MockCoordinatorEntity:
    def __init__(self, coordinator):
        self.coordinator = coordinator


class _EventEntity(_Entity):
    def _trigger_event(self, event_type, event_attributes=None):
        self.__dict__.setdefault("fired", []).append((event_type, event_attributes))


sys.modules["homeassistant.components.event"].EventEntity = _EventEntity
for _mod, _cls in (("number", "NumberEntity"), ("select", "SelectEntity"),
                   ("sensor", "SensorEntity"), ("switch", "SwitchEntity"),
                   ("binary_sensor", "BinarySensorEntity"), ("time", "TimeEntity")):
    setattr(sys.modules[f"homeassistant.components.{_mod}"], _cls,
            type(_cls, (_Entity,), {}))
sys.modules["homeassistant.helpers.update_coordinator"].CoordinatorEntity = MockCoordinatorEntity
sys.modules["homeassistant.components.button"].ButtonEntity = type("ButtonEntity", (_Entity,), {})
sys.modules["homeassistant.components.number"].RestoreNumber = type("RestoreNumber", (_Entity,), {})
sys.modules["homeassistant.core"].callback = lambda func: func


class Invalid(Exception):
    pass


class ServiceValidationError(Exception):
    pass


class HomeAssistantError(Exception):
    pass


sys.modules["voluptuous"].Invalid = Invalid
sys.modules["homeassistant.exceptions"].ServiceValidationError = ServiceValidationError
sys.modules["homeassistant.exceptions"].HomeAssistantError = HomeAssistantError

for _cached in [m for m in sys.modules if m.startswith("custom_components.aigosmart.")]:
    del sys.modules[_cached]

_BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..",
                                     "custom_components", "aigosmart"))


def _load(name):
    spec = importlib.util.spec_from_file_location(
        f"custom_components.aigosmart.{name}", os.path.join(_BASE, f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    mod.__package__ = "custom_components.aigosmart"
    sys.modules[f"custom_components.aigosmart.{name}"] = mod
    spec.loader.exec_module(mod)
    return mod


helpers = _load("helpers")
discovery = _load("discovery")
litter = _load("cat_litter")
clean_plan = _load("clean_plan")

# Shape from the mailed diagnostics (identifiers removed).
BOX = {"iotId": "litter", "productKey": "a10e9XKy2d2", "netType": "NET_WIFI",
       "categoryKey": "CatLitter", "productName": "Aigosmart -Smart cat litter  box",
       "nickName": "Aigosmart Caja de arena para gatos inteligente"}
PROPS = {
    "dndSwitch": 0,
    "planClean": [],
    "toiletRecord": {
        "duration": 229, "petid": 0, "weight2": 0, "weight1": 6840,
        "timestamp": 1797147383,
    },
    "language": 0,
    "toiletDay": 2,
    "cleanRecord": {"cleanmode": 1, "timestamp": 1797147805},
    "mode": 1,
    "wifiInfo": {"rssi": -62, "ssid": "home"},
    "autoDelay": 2,
    "childlock": 0,
    "dnd": {"BeginHour": 23, "EndHour": 7, "BeginMinute": 0, "EndMinute": 0},
    "status": 0,
}
TSL = {
    "properties": [
        {"identifier": "mode", "accessMode": "rw", "dataType": {
            "type": "enum", "specs": {"1": "auto", "2": "timer"}}},
        {"identifier": "led", "accessMode": "rw", "dataType": {
            "type": "enum", "specs": {"0": "off", "1": "on", "2": "dnd"}}},
        {"identifier": "fault", "accessMode": "r"},
        {"identifier": "replaceTime", "accessMode": "rw", "dataType": {
            "type": "int", "specs": {"min": "0", "max": "2147483647"}}},
        {"identifier": "weight", "accessMode": "r"},
        {"identifier": "autoDelay", "accessMode": "rw", "dataType": {
            "type": "int", "specs": {"min": "1", "max": "15"}}},
    ],
    "services": [
        {"identifier": "oneKey"},
        {"identifier": "devwtRst"},
        {"identifier": "clearData"},
        {"identifier": "horCab"},
        {"identifier": "awss_test"},
    ],
}


class TestPlan(unittest.TestCase):
    def test_parse_and_edit(self):
        raw = [
            {"Switch": 1, "Hour": 8, "Minute": 0},
            {"Switch": 0, "Hour": 20, "Minute": 15},
            {"Hour": 24, "Minute": 0},
        ]
        slots = litter.parse_clean_plan(raw)
        self.assertEqual([slot["time"] for slot in slots], ["08:00", "20:15", "00:00"])
        self.assertEqual([slot["enabled"] for slot in slots], [True, False, True])
        edited = litter.edit_clean_plan(raw, 1, enabled=True, hour=21, minute=5)
        self.assertEqual(edited[1], {"Switch": 1, "Hour": 21, "Minute": 5})
        self.assertEqual(edited[0], raw[0])
        self.assertIsNone(litter.edit_clean_plan(raw, 9))
        self.assertEqual(litter.parse_clean_plan(None), [])
        self.assertEqual(litter.parse_clean_plan("not json"), [])
        self.assertEqual(litter.parse_clean_plan('[{"Hour": 7, "Minute": 30}]')[0]["time"],
                         "07:30")

    def test_build_sorts_and_encodes(self):
        plan = litter.build_clean_plan([
            {"time": dtime(20, 30), "enabled": False},
            {"time": dtime(8, 0), "enabled": True},
        ])
        self.assertEqual(plan, [
            {"Switch": 1, "Hour": 8, "Minute": 0},
            {"Switch": 0, "Hour": 20, "Minute": 30},
        ])


class TestDetection(unittest.TestCase):
    def test_category_and_catalog(self):
        self.assertTrue(helpers.is_cat_litter_device(BOX))
        self.assertFalse(helpers.is_cat_litter_device(
            {"iotId": "f", "categoryKey": "petWaterFountain"}))
        bare = {"iotId": "x", "productKey": "a10e9XKy2d2"}
        self.assertTrue(helpers.is_cat_litter_device(bare, {"a10e9XKy2d2": "CatLitter"}))
        self.assertEqual(discovery.platform_for_device(BOX, {}), "catlitter")
        self.assertEqual(discovery.platform_for_device(bare, {"a10e9XKy2d2": "CatLitter"}),
                         "catlitter")


class _BoxBase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.coordinator = MagicMock()
        self.coordinator.devices = [BOX]
        self.coordinator.props = {"litter": dict(PROPS)}
        self.coordinator.props["litter"]["toiletRecord"] = dict(PROPS["toiletRecord"])
        self.coordinator.props["litter"]["cleanRecord"] = dict(PROPS["cleanRecord"])
        self.coordinator.props["litter"]["dnd"] = dict(PROPS["dnd"])
        self.coordinator.props["litter"]["wifiInfo"] = dict(PROPS["wifiInfo"])
        self.coordinator.is_device_online.return_value = True
        self.coordinator.last_update_success = True
        self.coordinator.tsl_models = {}
        self.coordinator.client = MagicMock()

        def _set_optimistic(iot_id, items, hold_duration=5.0):
            self.coordinator.props[iot_id].update(items)

        self.coordinator.async_set_optimistic_props.side_effect = _set_optimistic

    def make(self, platform):
        return litter.make_cat_litter_entities(
            platform, self.coordinator, None, {}, set())

    def by_name(self, platform, name):
        return next(entity for entity in self.make(platform) if entity._attr_name == name)

    def names(self, platform):
        return sorted(entity._attr_name for entity in self.make(platform))

    @staticmethod
    def with_commander(entity):
        entity._commander = MagicMock()
        entity._commander.async_send = AsyncMock()
        entity._commander.in_skip.return_value = False
        return entity


class TestEntities(_BoxBase):
    def test_snapshot_entities(self):
        self.assertEqual(self.names("switch"), ["Child lock", "Do not disturb"])
        self.assertEqual(self.names("select"), ["Mode", "Voice language"])
        self.assertEqual(self.names("number"), ["Clean delay"])
        self.assertEqual(self.names("time"), ["Do not disturb end", "Do not disturb start"])
        self.assertEqual(self.names("button"), [])
        self.assertEqual(self.names("binary_sensor"), ["Cat inside", "Cleaning"])
        self.assertEqual(self.names("event"), ["Clean", "Visit"])
        self.assertIn("Cat weight", self.names("sensor"))
        self.assertNotIn("Fault", self.names("sensor"))
        self.assertNotIn("Problem", self.names("binary_sensor"))

    def test_values_from_the_report(self):
        self.assertEqual(self.by_name("select", "Mode").current_option, "Automatic")
        self.assertEqual(self.by_name("select", "Voice language").current_option, "English")
        self.assertFalse(self.by_name("switch", "Child lock").is_on)
        self.assertFalse(self.by_name("switch", "Do not disturb").is_on)
        self.assertEqual(self.by_name("number", "Clean delay").native_value, 2)
        self.assertEqual(self.by_name("time", "Do not disturb start").native_value, dtime(23, 0))
        self.assertEqual(self.by_name("time", "Do not disturb end").native_value, dtime(7, 0))
        self.assertEqual(self.by_name("sensor", "Visits today").native_value, 2)
        self.assertEqual(self.by_name("sensor", "Visit duration").native_value, 229)
        self.assertEqual(self.by_name("sensor", "Cat weight").native_value, 6840)
        self.assertEqual(self.by_name("sensor", "Waste weight").native_value, 0)
        self.assertEqual(self.by_name("sensor", "Status").native_value, "idle")
        self.assertEqual(self.by_name("sensor", "Last clean mode").native_value, "automatic")
        self.assertEqual(self.by_name("sensor", "Wi-Fi signal").native_value, -62)
        self.assertEqual(self.by_name("sensor", "Clean schedule").native_value, "none")
        self.assertFalse(self.by_name("binary_sensor", "Cleaning").is_on)
        self.assertFalse(self.by_name("binary_sensor", "Cat inside").is_on)
        visit = self.by_name("sensor", "Last visit")
        self.assertEqual(visit.native_value, datetime.fromtimestamp(1797147383, timezone.utc))
        self.assertEqual(visit.extra_state_attributes["cat_weight_g"], 6840)

    async def test_writes(self):
        mode = self.with_commander(self.by_name("select", "Mode"))
        self.assertEqual(mode._attr_options, list(litter.MODES.values()))
        await mode.async_select_option("Soft stool")
        mode._commander.async_send.assert_awaited_with({"mode": 3})
        lock = self.with_commander(self.by_name("switch", "Child lock"))
        await lock.async_turn_on()
        lock._commander.async_send.assert_awaited_with({"childlock": 1})
        delay = self.with_commander(self.by_name("number", "Clean delay"))
        await delay.async_set_native_value(5)
        delay._commander.async_send.assert_awaited_with({"autoDelay": 5})
        start = self.with_commander(self.by_name("time", "Do not disturb start"))
        await start.async_set_value(dtime(22, 30))
        start._commander.async_send.assert_awaited_with({"dnd": {
            "BeginHour": 22, "BeginMinute": 30, "EndHour": 7, "EndMinute": 0,
        }})

    def test_status_flags(self):
        self.coordinator.props["litter"]["status"] = 8
        self.assertTrue(self.by_name("binary_sensor", "Cat inside").is_on)
        self.assertFalse(self.by_name("binary_sensor", "Cleaning").is_on)
        self.coordinator.props["litter"]["status"] = 1
        self.assertFalse(self.by_name("binary_sensor", "Cat inside").is_on)
        self.assertTrue(self.by_name("binary_sensor", "Cleaning").is_on)
        self.assertEqual(self.by_name("sensor", "Status").native_value, "cleaning_automatic")

    def test_events_ignore_history(self):
        visit = self.by_name("event", "Visit")
        self.assertFalse(getattr(visit, "fired", []))
        record = dict(PROPS["toiletRecord"], timestamp=1797147383 + 50, duration=12)
        visit._apply({"toiletRecord": record})
        self.assertEqual(visit.fired, [("visit", {
            "visited_at": datetime.fromtimestamp(1797147383 + 50, timezone.utc).isoformat(),
            "duration_s": 12,
            "cat_weight_g": 6840,
            "waste_weight_g": 0,
            "pet_id": 0,
        })])
        visit._apply({"toiletRecord": record})
        self.assertEqual(len(visit.fired), 1)

    async def test_schedule_slots(self):
        self.coordinator.props["litter"]["planClean"] = [
            {"Switch": 1, "Hour": 8, "Minute": 0},
            {"Switch": 0, "Hour": 20, "Minute": 15},
        ]
        self.assertEqual(self.names("switch"),
                         ["Child lock", "Clean 1", "Clean 2", "Do not disturb"])
        self.assertEqual(self.names("time"), [
            "Clean 1 time", "Clean 2 time", "Do not disturb end", "Do not disturb start"])
        self.assertEqual(self.by_name("sensor", "Clean schedule").native_value, "08:00")
        second = self.by_name("switch", "Clean 2")
        self.assertFalse(second.is_on)
        entity = self.with_commander(self.by_name("time", "Clean 2 time"))
        await entity.async_set_value(dtime(21, 0))
        entity._commander.async_send.assert_awaited_with({"planClean": [
            {"Switch": 1, "Hour": 8, "Minute": 0},
            {"Switch": 0, "Hour": 21, "Minute": 0},
        ]})


class TestTsl(_BoxBase):
    def setUp(self):
        super().setUp()
        self.coordinator.tsl_models = {"a10e9XKy2d2": TSL}

    def test_tsl_adds_services_and_limits_modes(self):
        self.assertEqual(self.names("button"), [
            "Calibrate", "Clean now", "Clear statistics", "Empty litter",
            "Level litter", "Mark litter replaced", "Reset weight"])
        self.assertNotIn("awss_test", [entity.key() for entity in self.make("button")])
        self.assertEqual(self.by_name("select", "Mode")._attr_options,
                         ["Automatic", "Scheduled"])
        self.assertEqual(self.names("select"), ["Indicator light", "Mode", "Voice language"])
        self.assertIn("Fault", self.names("sensor"))
        self.assertIn("Pet weight", self.names("sensor"))
        self.assertIn("Litter replaced", self.names("sensor"))
        problem = self.by_name("binary_sensor", "Problem")
        self.assertIsNone(problem.is_on)
        self.coordinator.props["litter"]["fault"] = 2
        self.assertTrue(self.by_name("binary_sensor", "Problem").is_on)
        self.assertEqual(self.by_name("sensor", "Fault").native_value, "bin_overweight")
        self.assertEqual(self.by_name("number", "Clean delay")._attr_native_min_value, 1)
        self.assertEqual(self.by_name("number", "Clean delay")._attr_native_max_value, 15)

    async def test_clean_now_invokes_one_key(self):
        button = self.by_name("button", "Clean now")

        async def _run(func, *args):
            return func(*args)

        button.hass = MagicMock()
        button.hass.async_add_executor_job = _run
        self.coordinator.async_refresh_device = AsyncMock()
        await button.async_press()
        self.coordinator.client.invoke_service.assert_called_once_with(
            "litter", "oneKey", {"oneKey": 1})
        self.coordinator.async_refresh_device.assert_awaited_with("litter")

    async def test_mark_litter_replaced_writes_now(self):
        button = self.with_commander(self.by_name("button", "Mark litter replaced"))
        await button.async_press()
        sent = button._commander.async_send.await_args.args[0]
        self.assertGreater(sent["replaceTime"], 1_700_000_000)


class TestCleanPlanService(_BoxBase):
    async def test_replaces_the_schedule(self):
        state = {"coordinator": self.coordinator, "client": MagicMock(), "pk_catalog": {}}
        self.coordinator.async_refresh_device = AsyncMock()

        async def _run(func, *args):
            return func(*args)

        hass = MagicMock()
        hass.async_add_executor_job = _run
        clean_plan.resolve_device = lambda _hass, _device_id: ("litter", state, "Box")
        call = SimpleNamespace(data={
            "device_id": "dev",
            "times": [
                {"time": dtime(20, 30), "enabled": False},
                {"time": dtime(8, 0), "enabled": True},
            ],
        })
        await clean_plan.async_handle_set_clean_plan(hass, call)
        state["client"].set_properties.assert_called_once_with("litter", {"planClean": [
            {"Switch": 1, "Hour": 8, "Minute": 0},
            {"Switch": 0, "Hour": 20, "Minute": 30},
        ]})

    async def test_rejects_other_devices(self):
        self.coordinator.devices = [{"iotId": "litter", "categoryKey": "Socket"}]
        state = {"coordinator": self.coordinator, "client": MagicMock(), "pk_catalog": {}}
        clean_plan.resolve_device = lambda _hass, _device_id: ("litter", state, "Plug")
        call = SimpleNamespace(data={"device_id": "dev", "times": []})
        with self.assertRaises(ServiceValidationError):
            await clean_plan.async_handle_set_clean_plan(MagicMock(), call)
