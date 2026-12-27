"""Wi-Fi password in the add-device form must be a password field."""
import os
import unittest

_CONFIG_FLOW = os.path.join(
    os.path.dirname(__file__), "..", "..",
    "custom_components", "aigosmart", "config_flow.py")


class TestWifiSchema(unittest.TestCase):
    def test_wifi_password_uses_password_selector(self):
        with open(_CONFIG_FLOW, encoding="utf-8") as fh:
            src = fh.read()
        self.assertIn("vol.Required(CONF_WIFI_PASSWORD): _PASSWORD_SELECTOR", src)
