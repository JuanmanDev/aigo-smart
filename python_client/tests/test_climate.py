"""Unit tests for the climate entity: on/off, heater presets and temperature."""
import importlib.util
import os
import sys
import unittest
from enum import IntFlag, StrEnum
from unittest.mock import AsyncMock, MagicMock

sys.modules["voluptuous"] = MagicMock()
ha_mock = MagicMock()
ha_mock.__path__ = []
sys.modules["homeassistant"] = ha_mock
for _mod in (
    "homeassistant.config_entries", "homeassistant.core", "homeassistant.helpers",
    "homeassistant.helpers.device_registry", "homeassistant.helpers.entity_platform",
    "homeassistant.helpers.update_coordinator", "homeassistant.const",
    "homeassistant.exceptions", "homeassistant.components",
    "homeassistant.components.climate",
):
    sys.modules[_mod] = MagicMock()


class ClimateEntityFeature(IntFlag):
    TARGET_TEMPERATURE = 1
    PRESET_MODE = 16
    TURN_OFF = 128
    TURN_ON = 256


class HVACMode(StrEnum):
    OFF = "off"
    HEAT = "heat"
    COOL = "cool"
    DRY = "dry"
    FAN_ONLY = "fan_only"


class MockClimateEntity:
    def async_write_ha_state(self):
        pass

    async def async_will_remove_from_hass(self):
        pass


class MockCoordinatorEntity:
    def __init__(self, coordinator):
        self.coordinator = coordinator

    async def async_added_to_hass(self):
        pass


_climate = sys.modules["homeassistant.components.climate"]
_climate.ClimateEntity = MockClimateEntity
_climate.ClimateEntityFeature = ClimateEntityFeature
_climate.HVACMode = HVACMode
_climate.ATTR_TEMPERATURE = "temperature"
sys.modules["homeassistant.helpers.update_coordinator"].CoordinatorEntity = MockCoordinatorEntity
sys.modules["homeassistant.core"].callback = lambda func: func

_spec = importlib.util.spec_from_file_location(
    "custom_components.aigosmart.climate",
    os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..",
                                 "custom_components", "aigosmart", "climate.py")))
climate_mod = importlib.util.module_from_spec(_spec)
climate_mod.__package__ = "custom_components.aigosmart"
sys.modules["custom_components.aigosmart.climate"] = climate_mod
_spec.loader.exec_module(climate_mod)


# The mode enum and targetTemperature range from a1SiH7M3puN (issue #14).
HEATER_TSL = {
    "properties": [
        {"identifier": "targetTemperature", "dataType": {
            "type": "int",
            "specs": {"min": "5", "max": "50", "step": "1", "unit": "°C"},
        }},
        {"identifier": "mode", "dataType": {
            "type": "enum",
            "specs": {"1": "除霜", "2": "ECO模式", "3": "正常模式"},
        }},
    ],
}


class TestClimateOnOff(unittest.IsolatedAsyncioTestCase):
    def _entity(self, category, props, product_key=""):
        coordinator = MagicMock()
        coordinator.props = {"ac": props}
        coordinator.is_device_online.return_value = True
        entity = climate_mod.AigoSmartClimate(
            coordinator,
            {"iotId": "ac", "categoryKey": category, "productKey": product_key},
            None)
        entity._commander = MagicMock()
        entity._commander.async_send = AsyncMock()
        return entity

    def test_declares_turn_on_off(self):
        feats = climate_mod.AigoSmartClimate._attr_supported_features
        self.assertIn(ClimateEntityFeature.TURN_ON, feats)
        self.assertIn(ClimateEntityFeature.TURN_OFF, feats)
        self.assertIn(ClimateEntityFeature.TARGET_TEMPERATURE, feats)

    async def test_turn_on_off_take_no_arguments(self):
        # HA calls entity.async_turn_on() / async_turn_off() without arguments
        ac = self._entity("AirConditioner", {"powerstate": 0})
        await ac.async_turn_on()
        ac._commander.async_send.assert_awaited_with({"powerstate": 1})
        self.assertEqual(ac.hvac_mode, HVACMode.COOL)
        await ac.async_turn_off()
        ac._commander.async_send.assert_awaited_with({"powerstate": 0})
        self.assertEqual(ac.hvac_mode, HVACMode.OFF)

    async def test_dehumidifier_turns_on_in_dry(self):
        dh = self._entity("Dehumidifier", {"powerstate": 0})
        await dh.async_turn_on()
        self.assertEqual(dh.hvac_mode, HVACMode.DRY)

    async def test_set_hvac_mode_unchanged(self):
        ac = self._entity("Heater", {"powerstate": 1})
        await ac.async_set_hvac_mode(HVACMode.OFF)
        ac._commander.async_send.assert_awaited_with({"powerstate": 0})

    def test_heater_is_heat_not_cool(self):
        heater = self._entity("Heater", {"powerstate": 1, "mode": 3})
        self.assertEqual(heater.hvac_mode, HVACMode.HEAT)
        self.assertEqual(heater._attr_hvac_modes, [HVACMode.OFF, HVACMode.HEAT])
        self.assertNotIn(ClimateEntityFeature.PRESET_MODE, heater._attr_supported_features)
        self.assertTrue(heater._temp_is_int)

    async def test_heater_turn_on_is_heat(self):
        heater = self._entity("Heater", {"powerstate": 0})
        await heater.async_turn_on()
        self.assertEqual(heater.hvac_mode, HVACMode.HEAT)
        heater._commander.async_send.assert_awaited_with({"powerstate": 1})

    async def test_heater_rejects_cool_mode(self):
        heater = self._entity("Heater", {"powerstate": 0})
        await heater.async_set_hvac_mode(HVACMode.COOL)
        self.assertEqual(heater.hvac_mode, HVACMode.HEAT)
        heater._commander.async_send.assert_awaited_with({"powerstate": 1})

    async def test_unknown_heater_sends_integer_temperature(self):
        heater = self._entity("Heater", {"powerstate": 1})
        await heater.async_set_temperature(temperature=21.6)
        heater._commander.async_send.assert_awaited_with({"targetTemperature": 22})
        self.assertEqual(heater.target_temperature, 22)

    def test_known_heater_profile(self):
        heater = self._entity(
            "heater",
            {"powerstate": 1, "mode": 1, "targetTemperature": 18},
            product_key="a1SiH7M3puN",
        )
        self.assertEqual(heater.hvac_mode, HVACMode.HEAT)
        self.assertEqual(heater._attr_min_temp, 5)
        self.assertEqual(heater._attr_max_temp, 50)
        self.assertEqual(heater._attr_preset_modes, ["Normal", "ECO", "Defrost"])
        self.assertEqual(heater.preset_mode, "Defrost")
        self.assertIn(ClimateEntityFeature.PRESET_MODE, heater._attr_supported_features)

    async def test_known_heater_preset_and_clamped_temperature(self):
        heater = self._entity("heater", {"powerstate": 1}, product_key="a1SiH7M3puN")
        await heater.async_set_preset_mode("ECO")
        heater._commander.async_send.assert_awaited_with({"mode": 2})
        self.assertEqual(heater.preset_mode, "ECO")
        await heater.async_set_preset_mode("Abtauen")
        self.assertEqual(heater._commander.async_send.await_count, 1)
        await heater.async_set_temperature(temperature=60)
        heater._commander.async_send.assert_awaited_with({"targetTemperature": 50})

    async def test_heater_loads_limits_from_tsl(self):
        heater = self._entity(
            "Heater",
            {"powerstate": 1, "mode": 2, "targetTemperature": 20},
            product_key="a1otherHeater",
        )
        heater._coordinator.async_get_tsl = AsyncMock(return_value=HEATER_TSL)
        await heater.async_added_to_hass()
        heater._coordinator.async_get_tsl.assert_awaited()
        self.assertEqual(heater._attr_min_temp, 5)
        self.assertEqual(heater._attr_max_temp, 50)
        self.assertEqual(heater._attr_preset_modes, ["Normal", "ECO", "Defrost"])
        self.assertEqual(heater.preset_mode, "ECO")
        self.assertTrue(heater._temp_is_int)

    def test_hvac_enum_is_not_treated_as_presets(self):
        heater = self._entity("Heater", {"powerstate": 1})
        applied = heater._apply_tsl({"properties": [{
            "identifier": "mode",
            "dataType": {"type": "enum", "specs": {"0": "制冷", "1": "制热"}},
        }]})
        self.assertFalse(applied)
        self.assertNotIn(ClimateEntityFeature.PRESET_MODE, heater._attr_supported_features)

    def test_dehumidifier_modes_are_off_and_dry(self):
        dh = self._entity("Dehumidifier", {"powerstate": 1})
        self.assertEqual(dh.hvac_mode, HVACMode.DRY)
        self.assertEqual(dh._attr_hvac_modes, [HVACMode.OFF, HVACMode.DRY])

    async def test_ac_temperature_keeps_fractional_value(self):
        ac = self._entity("AirConditioner", {"powerstate": 1})
        await ac.async_set_temperature(temperature=24.5)
        ac._commander.async_send.assert_awaited_with({"targetTemperature": 24.5})
        self.assertEqual(ac.target_temperature, 24.5)
        self.assertEqual(ac.hvac_mode, HVACMode.COOL)


if __name__ == "__main__":
    unittest.main()
