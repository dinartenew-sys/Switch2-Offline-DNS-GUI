"""Offline tests for the LAN and firewall helpers. The Windows helper scripts are
replaced with fakes, so no adapter or firewall rule is touched.

Run from the app folder:  python -m unittest discover -s tests
"""
import json
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import switch2_firewall  # noqa: E402
from switch2_firewall import run_firewall  # noqa: E402
from switch2_helper import run_helper  # noqa: E402
from switch2_lan import list_lan_adapters, run_lan  # noqa: E402

WINDOWS = os.name == "nt"
ADAPTER_ID = "243E8649-DD75-47EB-9DDE-43F543302F3F"
OTHER_ID = "75D0D78A-28CD-43A3-82DC-5E8218A02315"


def helper_result(returncode, stderr=""):
    return SimpleNamespace(returncode=returncode, stderr=stderr)


class LanTests(unittest.TestCase):
    @unittest.skipUnless(WINDOWS, "LAN helper is Windows-only")
    def test_restore_conflict_runs_cleanup_then_retries_restore(self):
        results = [helper_result(36), helper_result(0), helper_result(0)]
        actions = []

        def fake_helper(script, *args, **kwargs):
            actions.append(args[1])
            return results.pop(0)

        with mock.patch("switch2_lan.run_helper", side_effect=fake_helper):
            outcome = run_lan("restore", ADAPTER_ID, lambda line: None)

        self.assertEqual(outcome, "ready")
        self.assertEqual(actions, ["restore", "cleanup", "restore"])

    @unittest.skipUnless(WINDOWS, "LAN helper is Windows-only")
    def test_restore_conflict_stops_when_cleanup_fails(self):
        results = [helper_result(36), helper_result(36)]
        actions = []

        def fake_helper(script, *args, **kwargs):
            actions.append(args[1])
            return results.pop(0)

        with mock.patch("switch2_lan.run_helper", side_effect=fake_helper):
            outcome = run_lan("restore", ADAPTER_ID, lambda line: None)

        self.assertEqual(outcome, "failed")
        self.assertEqual(actions, ["restore", "cleanup"])

    @unittest.skipUnless(WINDOWS, "LAN helper is Windows-only")
    def test_restore_conflict_is_retried_only_once(self):
        results = [helper_result(36), helper_result(0), helper_result(36)]
        actions = []

        def fake_helper(script, *args, **kwargs):
            actions.append(args[1])
            return results.pop(0)

        with mock.patch("switch2_lan.run_helper", side_effect=fake_helper):
            outcome = run_lan("restore", ADAPTER_ID, lambda line: None)

        self.assertEqual(outcome, "failed")
        self.assertEqual(actions, ["restore", "cleanup", "restore"])

    @unittest.skipUnless(WINDOWS, "LAN helper is Windows-only")
    def test_restore_is_ready_when_only_the_router_address_is_missing(self):
        for code in (50, 51, 52):
            with self.subTest(code=code), \
                    mock.patch("switch2_lan.run_helper", return_value=helper_result(code)):
                self.assertEqual(run_lan("restore", ADAPTER_ID, lambda line: None), "ready")

    @unittest.skipUnless(WINDOWS, "LAN helper is Windows-only")
    def test_restore_is_retried_when_cleanup_only_lacks_a_router_address(self):
        results = [helper_result(36), helper_result(52), helper_result(0)]
        actions = []

        def fake_helper(script, *args, **kwargs):
            actions.append(args[1])
            return results.pop(0)

        with mock.patch("switch2_lan.run_helper", side_effect=fake_helper):
            outcome = run_lan("restore", ADAPTER_ID, lambda line: None)

        self.assertEqual(outcome, "ready")
        self.assertEqual(actions, ["restore", "cleanup", "restore"])

    @unittest.skipUnless(WINDOWS, "LAN helper is Windows-only")
    def test_renew_request_still_reports_a_failed_renewal(self):
        with mock.patch("switch2_lan.run_helper", return_value=helper_result(51)):
            self.assertEqual(run_lan("renew", ADAPTER_ID, lambda line: None), "failed")

    @unittest.skipUnless(WINDOWS, "LAN helper is Windows-only")
    def test_apply_pending_activation_is_reported_as_pending(self):
        with mock.patch("switch2_lan.run_helper", return_value=helper_result(40)):
            self.assertEqual(run_lan("apply", ADAPTER_ID, lambda line: None), "pending")

    @unittest.skipUnless(WINDOWS, "LAN helper is Windows-only")
    def test_renew_success_is_ready(self):
        with mock.patch("switch2_lan.run_helper", return_value=helper_result(0)):
            self.assertEqual(run_lan("renew", ADAPTER_ID, lambda line: None), "ready")

    @unittest.skipUnless(WINDOWS, "LAN helper is Windows-only")
    def test_failure_logs_the_friendly_message_then_the_helper_detail_once(self):
        messages = []
        detail = "The selected physical Ethernet adapter is unavailable."
        with mock.patch("switch2_lan.run_helper", return_value=helper_result(30, detail + "\n")):
            self.assertEqual(run_lan("apply", ADAPTER_ID, messages.append), "failed")
        self.assertEqual(messages, [
            "Applying the CIVSWITCH LAN settings…",
            "Windows could not find the selected physical Ethernet adapter. Refresh the adapter list.",
            detail,
        ])

    def test_unknown_lan_action_is_rejected(self):
        with self.assertRaises(ValueError):
            run_lan("reboot", ADAPTER_ID, lambda line: None)

    @unittest.skipUnless(WINDOWS, "adapter listing reads Windows adapters")
    def test_adapter_list_puts_up_adapters_first_then_by_name(self):
        rows = [
            {"id": OTHER_ID, "name": "Wired B", "status": "Down"},
            {"id": ADAPTER_ID, "name": "Ethernet", "status": "Up"},
        ]
        completed = SimpleNamespace(stdout=json.dumps(rows))
        with mock.patch("switch2_lan.subprocess.run", return_value=completed), \
                mock.patch("switch2_lan._has_backup", return_value=False):
            adapters = list_lan_adapters()

        self.assertEqual([adapter.name for adapter in adapters], ["Ethernet", "Wired B"])
        self.assertEqual(adapters[0].id, ADAPTER_ID.lower())
        self.assertFalse(adapters[0].has_backup)

    @unittest.skipUnless(WINDOWS, "adapter listing reads Windows adapters")
    def test_adapter_list_marks_the_adapter_with_a_default_route(self):
        rows = [
            {"id": ADAPTER_ID, "name": "Ethernet", "status": "Up", "has_default_route": True},
            {"id": OTHER_ID, "name": "USB Ethernet", "status": "Up", "has_default_route": False},
        ]
        completed = SimpleNamespace(stdout=json.dumps(rows))
        with mock.patch("switch2_lan.subprocess.run", return_value=completed),                 mock.patch("switch2_lan._has_backup", return_value=False):
            adapters = list_lan_adapters()

        self.assertEqual([(a.name, a.carries_internet) for a in adapters],
                         [("Ethernet", True), ("USB Ethernet", False)])

    @unittest.skipUnless(WINDOWS, "LAN helper is Windows-only")
    def test_apply_passes_the_lan_profile_to_the_helper(self):
        messages = []
        with mock.patch("switch2_lan.run_helper", return_value=helper_result(0)) as helper:
            self.assertEqual(run_lan("apply", ADAPTER_ID, messages.append, target_ip="10.0.0.1", prefix=30),
                             "ready")
        args = helper.call_args.args[1:]
        self.assertEqual(args[args.index("-TargetIp") + 1], "10.0.0.1")
        self.assertEqual(args[args.index("-TargetPrefix") + 1], "30")
        self.assertIn("10.0.0.1/30", messages[-1])

    @unittest.skipUnless(WINDOWS, "LAN helper is Windows-only")
    def test_only_a_dual_network_apply_asks_the_helper_to_refuse_the_internet_adapter(self):
        with mock.patch("switch2_lan.run_helper", return_value=helper_result(0)) as helper:
            run_lan("apply", ADAPTER_ID, lambda line: None)
            run_lan("apply", ADAPTER_ID, lambda line: None, refuse_internet_adapter=True)
            run_lan("restore", ADAPTER_ID, lambda line: None, refuse_internet_adapter=True)
        sent = [call.args for call in helper.call_args_list]
        self.assertNotIn("-RefuseInternetAdapter", sent[0])
        self.assertIn("-RefuseInternetAdapter", sent[1])
        self.assertNotIn("-RefuseInternetAdapter", sent[2])

    @unittest.skipUnless(WINDOWS, "LAN helper is Windows-only")
    def test_apply_to_the_internet_adapter_is_refused(self):
        messages = []
        with mock.patch("switch2_lan.run_helper", return_value=helper_result(42)):
            self.assertEqual(run_lan("apply", ADAPTER_ID, messages.append), "failed")
        self.assertIn("carries your internet connection", messages[-1])


class FirewallTests(unittest.TestCase):
    def test_unknown_firewall_action_is_rejected(self):
        with self.assertRaises(ValueError):
            run_firewall("open", lambda line: None)

    @unittest.skipUnless(WINDOWS, "firewall helper is Windows-only")
    def test_add_can_tie_the_rules_to_one_adapter(self):
        calls = []

        def fake_helper(script, *args, **kwargs):
            calls.append(args)
            return helper_result(0)

        messages = []
        with mock.patch("switch2_firewall.run_helper", side_effect=fake_helper):
            self.assertTrue(run_firewall("add", messages.append, interface_alias="USB Ethernet"))
            self.assertTrue(run_firewall("remove", messages.append, interface_alias="USB Ethernet"))
        self.assertEqual(calls[0], ("-Action", "add", "-InterfaceAlias", "USB Ethernet"))
        self.assertEqual(calls[1], ("-Action", "remove"))
        self.assertIn("on USB Ethernet only", messages[1])

    @unittest.skipUnless(WINDOWS, "firewall helper is Windows-only")
    def test_add_scopes_the_rules_to_the_lan_profile(self):
        calls = []

        def fake_helper(script, *args, **kwargs):
            calls.append(args)
            return helper_result(0)

        with mock.patch("switch2_firewall.run_helper", side_effect=fake_helper):
            self.assertTrue(run_firewall("add", lambda line: None, local_ip="10.0.0.1", remote_ip="10.0.0.2"))
            self.assertTrue(run_firewall("remove", lambda line: None, local_ip="10.0.0.1", remote_ip="10.0.0.2"))
        self.assertEqual(calls[0], ("-Action", "add", "-LocalAddress", "10.0.0.1", "-RemoteAddress", "10.0.0.2"))
        self.assertEqual(calls[1], ("-Action", "remove"))

    @unittest.skipUnless(WINDOWS, "firewall helper is Windows-only")
    def test_add_reports_success(self):
        messages = []
        with mock.patch("switch2_firewall.run_helper", return_value=helper_result(0)):
            self.assertTrue(run_firewall("add", messages.append))
        self.assertEqual(messages[-1], "GUI firewall rules installed (UDP 53, TCP 80).")

    @unittest.skipUnless(WINDOWS, "firewall helper is Windows-only")
    def test_failure_logs_the_friendly_message_then_the_helper_detail(self):
        messages = []
        with mock.patch("switch2_firewall.run_helper", return_value=helper_result(24, "Access is denied.\n")):
            self.assertFalse(run_firewall("remove", messages.append))
        self.assertEqual(messages, [
            "Asking Windows to remove the firewall rules…",
            "Windows could not read the local firewall rules. Check the Windows Firewall service.",
            "Access is denied.",
        ])

    @unittest.skipUnless(WINDOWS, "firewall helper is Windows-only")
    def test_missing_administrator_rights_are_reported(self):
        messages = []
        with mock.patch("switch2_firewall.run_helper", return_value=helper_result(12)):
            self.assertFalse(run_firewall("add", messages.append))
        self.assertEqual(messages[-1], "Windows did not grant administrator rights for the firewall request.")


class HelperTests(unittest.TestCase):
    @unittest.skipUnless(WINDOWS, "the helpers are started with a Windows-only process flag")
    def test_every_helper_is_started_as_already_elevated(self):
        with mock.patch("switch2_helper.subprocess.run") as run:
            run_helper(switch2_firewall.__file__, "-Action", "add")
        command = run.call_args.args[0]
        self.assertTrue(command[command.index("-File") + 1].endswith("switch2_firewall.ps1"))
        self.assertEqual(command[-3:], ["-Action", "add", "-Elevated"])


if __name__ == "__main__":
    unittest.main()
