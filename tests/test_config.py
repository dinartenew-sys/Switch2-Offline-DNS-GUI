"""Offline tests for the custom LAN profile config. No network or Windows calls."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import switch2_config  # noqa: E402
from switch2_config import (  # noqa: E402
    DEFAULT_PROFILE, LanProfile, load_profile, save_profile, validate_profile,
)


class ValidateTests(unittest.TestCase):
    def test_accepts_the_default_profile(self):
        profile = validate_profile("192.168.77.1", "192.168.77.2", 24)
        self.assertEqual((profile.pc_ip, profile.switch_ip, profile.prefix),
                         ("192.168.77.1", "192.168.77.2", 24))
        self.assertEqual(profile.mask, "255.255.255.0")

    def test_accepts_another_private_subnet(self):
        self.assertEqual(validate_profile("10.0.0.1", "10.0.0.2", 24).pc_ip, "10.0.0.1")

    def test_accepts_a_smaller_prefix_and_derives_its_mask(self):
        profile = validate_profile("192.168.5.1", "192.168.5.2", 30)
        self.assertEqual(profile.prefix, 30)
        self.assertEqual(profile.mask, "255.255.255.252")

    def test_strips_surrounding_whitespace(self):
        self.assertEqual(validate_profile("  192.168.77.1 ", "192.168.77.2 ", " 24 ").pc_ip, "192.168.77.1")

    def test_rejects_public_addresses(self):
        with self.assertRaisesRegex(ValueError, "private"):
            validate_profile("8.8.8.8", "8.8.4.4", 24)

    def test_rejects_loopback(self):
        with self.assertRaisesRegex(ValueError, "private"):
            validate_profile("127.0.0.1", "127.0.0.2", 24)

    def test_rejects_identical_addresses(self):
        with self.assertRaisesRegex(ValueError, "different"):
            validate_profile("192.168.77.1", "192.168.77.1", 24)

    def test_rejects_switch_outside_the_subnet(self):
        with self.assertRaisesRegex(ValueError, "subnet"):
            validate_profile("192.168.77.1", "192.168.78.2", 24)

    def test_rejects_prefix_out_of_range_or_not_a_number(self):
        for prefix in (8, 31, "x", 0):
            with self.subTest(prefix=prefix), self.assertRaises(ValueError):
                validate_profile("192.168.77.1", "192.168.77.2", prefix)

    def test_rejects_network_and_broadcast_hosts(self):
        with self.assertRaisesRegex(ValueError, "network address"):
            validate_profile("192.168.77.0", "192.168.77.2", 24)
        with self.assertRaisesRegex(ValueError, "broadcast"):
            validate_profile("192.168.77.1", "192.168.77.255", 24)

    def test_rejects_malformed_addresses(self):
        with self.assertRaises(ValueError):
            validate_profile("not-an-ip", "192.168.77.2", 24)


class LoadSaveTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._original = switch2_config.PREFS_FILE
        switch2_config.PREFS_FILE = Path(self._tmp.name, "prefs.json")
        self.prefs = switch2_config.PREFS_FILE

    def tearDown(self):
        switch2_config.PREFS_FILE = self._original
        self._tmp.cleanup()

    def test_missing_file_gives_the_default(self):
        self.assertEqual(load_profile(), DEFAULT_PROFILE)

    def test_round_trip(self):
        self.assertTrue(save_profile(LanProfile("10.0.0.1", "10.0.0.2", 24)))
        self.assertEqual(load_profile(), LanProfile("10.0.0.1", "10.0.0.2", 24))

    def test_save_preserves_other_preference_keys(self):
        self.prefs.write_text(json.dumps({"theme_mode": "light"}), encoding="utf-8")
        save_profile(LanProfile("10.0.0.1", "10.0.0.2", 24))
        data = json.loads(self.prefs.read_text(encoding="utf-8"))
        self.assertEqual(data["theme_mode"], "light")
        self.assertEqual(data["lan_profile"]["pc_ip"], "10.0.0.1")

    def test_invalid_saved_profile_falls_back_to_default(self):
        self.prefs.write_text(
            json.dumps({"lan_profile": {"pc_ip": "8.8.8.8", "switch_ip": "8.8.4.4", "prefix": 24}}),
            encoding="utf-8")
        self.assertEqual(load_profile(), DEFAULT_PROFILE)

    def test_corrupt_file_falls_back_to_default(self):
        self.prefs.write_text("{ not json", encoding="utf-8")
        self.assertEqual(load_profile(), DEFAULT_PROFILE)

    def test_settings_round_trip_and_keep_other_keys(self):
        self.prefs.write_text(json.dumps({"theme": "light"}), encoding="utf-8")
        self.assertFalse(switch2_config.load_setting("strict_offline", False))
        self.assertTrue(switch2_config.save_setting("strict_offline", True))
        self.assertTrue(switch2_config.load_setting("strict_offline", False))
        save_profile(LanProfile("10.0.0.1", "10.0.0.2", 24))
        data = json.loads(self.prefs.read_text(encoding="utf-8"))
        self.assertEqual((data["theme"], data["settings"]["strict_offline"]), ("light", True))

    def test_a_non_boolean_setting_falls_back_to_the_default(self):
        self.prefs.write_text(json.dumps({"settings": {"strict_offline": "yes"}}), encoding="utf-8")
        self.assertFalse(switch2_config.load_setting("strict_offline", False))


if __name__ == "__main__":
    unittest.main()
