"""Offline tests for the main window. Windows reads and the elevated helpers are
replaced with fakes and the window stays hidden, so no adapter, firewall rule, or
UAC prompt is touched. The server test binds only to 127.0.0.1 on free high ports.

Run from the app folder:  python -m unittest discover -s tests
"""
import functools
import importlib.machinery
import importlib.util
import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

APP_FOLDER = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP_FOLDER))

from support import free_port  # noqa: E402

WINDOWS = os.name == "nt"
SETUP_OK = (("Ethernet", "pass", ""), ("Default routes", "pass", ""), ("Isolation", "pass", ""),
            ("Firewall", "pass", ""))
ADAPTER_ID = "243E8649-DD75-47EB-9DDE-43F543302F3F"
BUILD_ID = "3178db8 (2026-11-10)"


@functools.lru_cache(maxsize=None)
def load_gui():
    """Import the .pyw without letting it relaunch itself as administrator."""
    import ctypes

    loader = importlib.machinery.SourceFileLoader(
        "switch2_gui", str(APP_FOLDER / "Switch2_Offline_DNS_GUI.pyw")
    )
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    with mock.patch.object(ctypes.windll.shell32, "IsUserAnAdmin", return_value=1):
        loader.exec_module(module)
    return module


@unittest.skipUnless(WINDOWS, "the GUI is Windows-only")
class RelaunchTests(unittest.TestCase):
    def test_relaunch_as_administrator_keeps_a_script_path_with_spaces_whole(self):
        import ctypes

        app = load_gui()
        script = r"C:\Folder With Spaces\Switch2_Offline_DNS_GUI.pyw"
        shell32 = ctypes.windll.shell32
        with mock.patch.object(shell32, "IsUserAnAdmin", return_value=0), \
                mock.patch.object(shell32, "ShellExecuteW") as launch, \
                mock.patch.object(sys, "argv", [script]), \
                self.assertRaises(SystemExit):
            app.request_admin()
        self.assertEqual(launch.call_args.args[3], f'"{script}"')


@unittest.skipUnless(WINDOWS, "the GUI is Windows-only")
class MainWindowTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk

        import switch2_dialogs
        import switch2_link

        app = load_gui()
        self.setup_checks = 0
        self.adapter_requests = []
        self.callback_errors = []
        self.hold_setup_check = threading.Event()
        self.hold_firewall = threading.Event()
        self.hold_setup_check.set()
        self.hold_firewall.set()
        self.link_states = {"Ethernet": True}
        self.switch_answers = threading.Event()
        self.probes = []

        def fake_probe(address):
            self.probes.append(address)
            return self.switch_answers.is_set()

        self.setup_rows = [SETUP_OK]

        def fake_setup_check(*args, **kwargs):
            self.setup_checks += 1
            self.hold_setup_check.wait(10)
            return self.setup_rows.pop(0) if len(self.setup_rows) > 1 else self.setup_rows[0]

        self.firewall_calls = []

        def fake_firewall(action, log, interface_alias=None, local_ip=None, remote_ip=None, **ports):
            self.firewall_ports.append(ports)
            self.firewall_calls.append((action, interface_alias))
            self.firewall_scopes.append((local_ip, remote_ip))
            self.hold_firewall.wait(10)
            return True

        self.firewall_scopes = []
        self.firewall_ports = []
        # Never read or write the real ~/.switch2_prefs.json from a test.
        import switch2_config
        prefs_folder = tempfile.TemporaryDirectory()
        self.addCleanup(prefs_folder.cleanup)
        self.prefs_file = Path(prefs_folder.name, "prefs.json")
        self.replace(switch2_config, "PREFS_FILE", self.prefs_file)
        # History, the payload library and logs go to app data; keep them in the temp folder too.
        self.app_data = Path(prefs_folder.name, "appdata")
        environment = mock.patch.dict(os.environ, {"LOCALAPPDATA": str(self.app_data)})
        environment.start()
        self.addCleanup(environment.stop)
        self.profile_applied = False
        self.replace(switch2_dialogs, "any_backup_saved", lambda: self.profile_applied)

        def fake_adapter_action(action, adapter_id, log, *, profile_ip="192.168.77.1"):
            self.adapter_requests.append(action)
            return True

        self.replace(app, "run_preflight", fake_setup_check)
        self.replace(app, "run_firewall", fake_firewall)
        self.replace(app, "check_ethernet", lambda host, prefix=24: ("pass", ""))
        self.isolation_results = [("pass", "ok")]
        self.replace(app, "check_isolation",
                     lambda host: self.isolation_results.pop(0) if len(self.isolation_results) > 1
                     else self.isolation_results[0])
        self.replace(app, "check_target_route", lambda host, prefix, target: ("pass", "direct", None))
        self.backup_saved = False
        self.replace(app, "any_backup_saved", lambda: self.backup_saved)
        self.replace(app.SwitchGui, "_open_session_log", lambda gui: (None, None))
        self.replace(app, "build_id", lambda: BUILD_ID)
        # A hidden window cannot take the modal grab.
        self.replace(switch2_dialogs, "show_dialog", lambda window, root: None)
        self.replace(switch2_dialogs, "list_other_adapters_with_default_route",
                     lambda host: ((ADAPTER_ID, "Wi-Fi", "Up"),))
        self.replace(switch2_dialogs, "run_adapter_action", fake_adapter_action)
        # The link watcher thread polls fakes, quickly, instead of Windows and the cable.
        self.replace(switch2_link, "read_wired_links", lambda: dict(self.link_states))
        self.replace(switch2_link, "ping", fake_probe)
        self.replace(switch2_link, "LINK_POLL_INTERVAL", 0.02)
        self.replace(switch2_link, "PROBE_INTERVAL", 0.02)
        self.replace(app, "LINK_SETTLE_MS", 200)

        self.root = tk.Tk()
        self.root.withdraw()
        self.root.report_callback_exception = lambda kind, error, trace: self.callback_errors.append(error)
        self.gui = app.SwitchGui(
            self.root, host="127.0.0.1", switch_ip="127.0.0.1",
            dns_port=free_port(socket.SOCK_DGRAM), http_port=free_port(socket.SOCK_STREAM),
        )
        self.gui.diagnostic_enabled = False
        self.wait_until_idle()

    def tearDown(self):
        self.gui.link_watch_stop.set()
        self.hold_setup_check.set()
        self.hold_firewall.set()
        if self.gui.responders is not None:
            self.gui.responders.close()
        # The window's 60 ms event timer would otherwise fire inside the next test's window.
        for timer in self.root.tk.splitlist(self.root.tk.call("after", "info")):
            self.root.after_cancel(timer)
        self.root.destroy()

    def replace(self, target, name, new):
        patcher = mock.patch.object(target, name, new)
        patcher.start()
        self.addCleanup(patcher.stop)

    def wait_until(self, done, timeout=10):
        """Run the window's own event loop until `done()`; an error in it fails the test."""
        deadline = time.monotonic() + timeout
        while True:
            if self.callback_errors:
                raise self.callback_errors[0]
            if done():
                return
            self.assertLess(time.monotonic(), deadline, "timed out waiting for the window")
            self.root.update()
            time.sleep(0.01)

    def wait_until_idle(self):
        self.wait_until(lambda: not self.gui.pending)

    def wait_until_probed(self, count):
        """Let the watcher send `count` more probes and the window show whatever they logged."""
        probed = len(self.probes) + count
        self.wait_until(lambda: len(self.probes) > probed and self.gui.events.empty())

    def tagged_lines(self, tag):
        view = self.gui.log_view
        ranges = view.tag_ranges(tag)
        return [view.get(start, end) for start, end in zip(ranges[::2], ranges[1::2])]

    def test_start_server_listens_and_confirms_the_wired_test(self):
        self.gui.start()
        self.wait_until_idle()
        self.assertEqual(self.gui.status["text"], "SERVER RUNNING")

        # The self-test arrives from the address configured here as the Switch 2.
        self.gui.test()
        self.wait_until_idle()
        self.assertEqual(self.gui.check_status["text"], "PC self-test passed")
        self.wait_until(lambda: "Connection test confirmed" in self.gui.log_view.get("1.0", "end"))

        self.gui.stop()
        self.wait_until_idle()
        self.assertEqual(self.gui.status["text"], "SERVER STOPPED")

    def test_setup_check_requested_during_a_running_one_runs_after_it(self):
        before = self.setup_checks
        self.hold_setup_check.clear()
        self.gui.refresh_setup()
        self.gui.refresh_setup()
        self.hold_setup_check.set()
        self.wait_until_idle()
        self.assertEqual(self.setup_checks, before + 2)
        self.assertEqual(self.gui.setup_rows["Ethernet"][0]["text"], "OK")

    def test_full_sequence_waits_for_a_running_firewall_request(self):
        self.assertEqual(str(self.gui.sequence_button["state"]), "normal")
        self.hold_firewall.clear()
        self.gui.firewall("remove")
        self.assertEqual(str(self.gui.sequence_button["state"]), "disabled")
        self.hold_firewall.set()
        self.wait_until_idle()

    def test_window_title_and_activity_log_name_the_build(self):
        self.assertTrue(self.root.title().endswith(f"build {BUILD_ID}"), self.root.title())
        self.wait_until(lambda: f"Build {BUILD_ID}." in self.gui.log_view.get("1.0", "end"))
        self.assertIn(f"Build:     {BUILD_ID}", self.gui.build_diagnostics_report())

    def test_link_messages_are_coloured_by_state(self):
        self.gui.log("Ethernet connected")
        self.gui.log("Ethernet disconnected. Check the cable and that the dock is on.")
        self.wait_until(lambda: self.gui.log_view.tag_ranges("link_down"))
        self.assertTrue(self.gui.log_view.tag_ranges("link_up"))
        self.assertEqual(str(self.gui.log_view.tag_cget("link_up", "foreground")), "#66E0CA")
        self.assertEqual(str(self.gui.log_view.tag_cget("link_down", "foreground")), "#FFABAB")

    def test_dual_network_mode_locks_manage_and_refuses_to_start_without_isolation(self):
        self.gui.dual_network = True
        self.gui.refresh_buttons()
        self.assertEqual(str(self.gui.manage_adapters_button["state"]), "disabled")
        self.isolation_results = [("fail", "Internet Connection Sharing is on for Ethernet.")]
        self.gui.start()
        self.wait_until_idle()
        self.assertEqual(self.gui.status["text"], "START FAILED")
        self.wait_until(lambda: "Isolation check did not pass" in self.gui.log_view.get("1.0", "end"))

    def test_dual_network_watchdog_stops_the_server_when_isolation_breaks(self):
        app = load_gui()
        self.replace(app, "ISOLATION_CHECK_INTERVAL", 0.05)
        self.gui.dual_network = True
        self.isolation_results = [("pass", "ok"), ("fail", "forwarding is enabled on Ethernet (IPv4)")]
        self.gui.start()
        self.wait_until(lambda: self.gui.status["text"] == "SERVER RUNNING")
        self.wait_until(lambda: self.gui.status["text"] == "SERVER STOPPED" and not self.gui.pending)
        self.assertIn("Stopping the server", self.gui.log_view.get("1.0", "end"))

    def test_watchdog_stops_the_server_when_isolation_cannot_be_confirmed(self):
        # Finding 3: unknown, warn, and a failed check all stop the server, like startup.
        app = load_gui()
        self.replace(app, "ISOLATION_CHECK_INTERVAL", 0.05)
        self.gui.dual_network = True

        def broken(host):
            raise OSError("read failed")

        for second in (("unknown", "Unable to read."), ("warn", "Sharing state unknown."), broken):
            with self.subTest(second=second):
                if callable(second):
                    results = iter([lambda host: ("pass", "ok"), broken])
                    self.replace(app, "check_isolation", lambda host: next(results)(host))
                else:
                    self.isolation_results = [("pass", "ok"), second]
                self.gui.start()
                self.wait_until(lambda: self.gui.status["text"] == "SERVER RUNNING")
                self.wait_until(lambda: self.gui.status["text"] == "SERVER STOPPED" and not self.gui.pending)
                self.assertIn("Stopping the server", self.gui.log_view.get("1.0", "end"))

    def test_watchdog_failure_during_a_manual_stop_starts_no_second_stop(self):
        # Finding 5: a second stop worker used to raise KeyError and halt event processing.
        stops = []
        self.gui.start()
        self.wait_until(lambda: self.gui.status["text"] == "SERVER RUNNING" and not self.gui.pending)
        real_close = self.gui.responders.close
        release = threading.Event()

        def slow_close():
            stops.append(1)
            release.wait(10)
            real_close()

        self.gui.responders.close = slow_close
        self.gui.stop()
        self.gui.events.put(("finished", ("isolation", ("fail", "forwarding is enabled"))))
        self.gui.pending.add("isolation")
        self.wait_until(lambda: "isolation" not in self.gui.pending)
        release.set()
        self.wait_until(lambda: self.gui.status["text"] == "SERVER STOPPED" and not self.gui.pending)
        self.assertEqual(stops, [1])
        # The event loop is still alive: a later log line still reaches the window.
        self.gui.log("still processing")
        self.wait_until(lambda: "still processing" in self.gui.log_view.get("1.0", "end"))

    def test_network_mode_cannot_change_while_the_server_runs(self):
        # Finding 4: the running server keeps the checks of the mode it started in.
        self.gui.firewall_rules_active = False
        self.gui.start()
        self.wait_until(lambda: self.gui.status["text"] == "SERVER RUNNING" and not self.gui.pending)
        dialog = self.open_advanced()
        dialog.dual_var.set(True)
        dialog.apply()
        self.assertFalse(self.gui.dual_network)
        self.assertIn("Stop the server first", dialog.feedback["text"])
        dialog.dismiss()
        self.gui.stop()
        self.wait_until_idle()

    def test_network_mode_change_waits_for_the_firewall_rules_to_be_removed(self):
        for active, expected in ((True, "Remove the firewall rules first"), (None, "has not confirmed")):
            with self.subTest(active=active):
                self.gui.firewall_rules_active = active
                dialog = self.open_advanced()
                dialog.dual_var.set(True)
                dialog.apply()
                self.assertFalse(self.gui.dual_network)
                self.assertIn(expected, dialog.feedback["text"])
                dialog.dismiss()
        self.gui.firewall_rules_active = False
        dialog = self.open_advanced()
        dialog.dual_var.set(True)
        dialog.apply()
        self.assertTrue(self.gui.dual_network)

    def test_strict_offline_refuses_to_start_on_a_fresh_warning(self):
        self.gui.strict_offline = True
        self.setup_rows = [(("Ethernet", "pass", ""), ("Default routes", "warn", "IPv6 on Ethernet."),
                            ("Isolation", "pass", ""), ("Firewall", "pass", ""))]
        before = self.setup_checks
        self.gui.start()
        self.wait_until_idle()
        self.assertEqual(self.gui.status["text"], "START FAILED")
        self.assertGreater(self.setup_checks, before)  # a fresh read, not the cached rows
        self.wait_until(lambda: "Strict offline: Default routes is CHECK" in self.gui.log_view.get("1.0", "end"))

    def test_strict_offline_treats_a_missing_check_as_a_refusal(self):
        self.gui.strict_offline = True
        self.setup_rows = [(("Ethernet", "pass", ""), ("Default routes", "pass", ""))]
        self.gui.start()
        self.wait_until_idle()
        self.assertEqual(self.gui.status["text"], "START FAILED")
        self.wait_until(lambda: "Isolation is UNKNOWN" in self.gui.log_view.get("1.0", "end"))

    def test_strict_offline_watchdog_runs_in_direct_cable_mode_and_stops_on_unknown(self):
        app = load_gui()
        self.replace(app, "ISOLATION_CHECK_INTERVAL", 0.05)
        self.gui.strict_offline = True
        unreadable = (("Ethernet", "pass", ""), ("Default routes", "unknown", "Unable to read IPv6."),
                      ("Isolation", "pass", ""), ("Firewall", "pass", ""))
        self.setup_rows = [SETUP_OK, unreadable]
        self.gui.start()
        self.wait_until(lambda: self.gui.status["text"] == "SERVER RUNNING")
        self.wait_until(lambda: self.gui.status["text"] == "SERVER STOPPED" and not self.gui.pending)
        self.assertIn("could not confirm isolation: Default routes: Unable to read IPv6.",
                      self.gui.log_view.get("1.0", "end"))

    def test_without_strict_offline_direct_cable_mode_keeps_its_old_start(self):
        self.setup_rows = [(("Ethernet", "pass", ""), ("Default routes", "warn", "IPv6 on Ethernet."),
                            ("Isolation", "pass", ""), ("Firewall", "pass", ""))]
        self.gui.start()
        self.wait_until_idle()
        self.assertEqual(self.gui.status["text"], "SERVER RUNNING")
        self.assertIsNone(self.gui.isolation_timer)
        self.gui.stop()
        self.wait_until_idle()

    def test_strict_offline_setting_is_saved_and_locked_while_running(self):
        dialog = self.open_advanced()
        dialog.strict_var.set(True)
        dialog.apply()
        self.assertTrue(self.gui.strict_offline)
        self.assertTrue(json.loads(self.prefs_file.read_text(encoding="utf-8"))["settings"]["strict_offline"])
        self.assertIn("Strict offline", self.gui.mode_label["text"])
        self.gui.start()
        self.wait_until(lambda: self.gui.status["text"] == "SERVER RUNNING" and not self.gui.pending)
        dialog = self.open_advanced()
        dialog.strict_var.set(False)
        dialog.apply()
        self.assertTrue(self.gui.strict_offline)
        self.assertIn("Stop the server first", dialog.feedback["text"])
        dialog.dismiss()
        self.gui.stop()
        self.wait_until_idle()

    def payload_file(self, text="log('hi')"):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        payload = Path(folder.name, "test.js")
        payload.write_text(text, encoding="utf-8")
        return payload

    def history(self, demo=False):
        from switch2_history import load_records
        return load_records(demo=demo)

    def send_and_wait(self, payload, *, confirm=True):
        app = load_gui()
        questions = []
        self.replace(app.messagebox, "askyesno", lambda title, message, **kwargs: questions.append(message) or confirm)
        self.gui.inject_payload_path.set(str(payload))
        self.gui.send_payload()
        self.wait_until_idle()
        return questions

    def test_send_confirms_the_exact_digest_and_records_the_attempt(self):
        import hashlib

        from switch2_demo import LoopbackLoader

        loader = LoopbackLoader().start()
        self.addCleanup(loader.close)
        self.gui.inject_target_port.set(str(loader.port))
        payload = self.payload_file()
        digest = hashlib.sha256(b"log('hi')").hexdigest()
        questions = self.send_and_wait(payload)
        self.assertIn(f"SHA-256 of those bytes: {digest}", questions[0])
        self.assertIn("does not show they are safe", questions[0])
        self.assertEqual(self.gui.inject_status["text"], "SENT · REPLY")
        self.wait_until(lambda: "console execution is not confirmed" in self.gui.log_view.get("1.0", "end"))
        (record,) = self.history()
        self.assertEqual((record["kind"], record["outcome"]), ("payload_send", "reply_received"))
        self.assertEqual(record["context"]["sha256"], digest)
        self.assertEqual([stage["stage"] for stage in record["stages"]],
                         ["checking", "connecting", "sending", "waiting"])
        self.assertIn("Route to 127.0.0.1", [check["name"] for check in record["checks"]])

    def test_a_library_digest_mismatch_refuses_before_asking(self):
        import switch2_payloads

        payload = self.payload_file()
        entry = switch2_payloads.PayloadEntry(path=str(payload), name="Test", expected_sha256="0" * 64)
        switch2_payloads.save_library((entry,))
        questions = self.send_and_wait(payload)
        self.assertEqual(questions, [])
        self.assertEqual(self.gui.inject_status["text"], "DIGEST MISMATCH")
        self.assertEqual(self.history()[0]["outcome"], "not_sent")

    def test_an_interrupted_send_is_reported_and_never_resent(self):
        from switch2_injector import TransferInterrupted

        app = load_gui()
        calls = []

        def interrupted(*args, **kwargs):
            calls.append(1)
            kwargs["progress"]("connecting")
            kwargs["progress"]("sending")
            raise TransferInterrupted("sending", ConnectionResetError("reset by peer"))

        self.replace(app, "send_js", interrupted)
        self.send_and_wait(self.payload_file())
        self.assertEqual(calls, [1])
        self.assertEqual(self.gui.inject_status["text"], "SEND INTERRUPTED")
        self.wait_until(lambda: "will not be sent again automatically" in self.gui.log_view.get("1.0", "end"))
        self.assertEqual(self.history()[0]["outcome"], "transmission_started")

    def test_an_unexpected_error_after_sending_began_is_not_reported_as_not_sent(self):
        app = load_gui()

        def broken(*args, progress=None, **kwargs):
            progress("connecting")
            progress("sending")
            raise TypeError("unexpected")

        self.replace(app, "send_js", broken)
        self.send_and_wait(self.payload_file())
        self.assertEqual(self.gui.inject_status["text"], "SEND INTERRUPTED")

    def test_library_button_is_usable_again_after_using_an_entry(self):
        import switch2_payloads

        payload = self.payload_file()
        switch2_payloads.save_library((switch2_payloads.PayloadEntry(path=str(payload), name="Test"),))
        self.gui.open_library()
        self.assertEqual(str(self.gui.inject_library["state"]), "disabled")
        dialog = self.gui.library_dialog
        dialog.select(str(payload))
        dialog.use()
        self.assertIsNone(self.gui.library_dialog)
        self.assertEqual(self.gui.inject_payload_path.get(), str(payload))
        self.assertEqual(str(self.gui.inject_library["state"]), "normal")
        self.assertEqual(str(self.gui.inject_send["state"]), "normal")

    def test_cancel_while_waiting_reports_sent_without_a_reply(self):
        from switch2_injector import TransferInterrupted

        app = load_gui()
        waiting = threading.Event()

        def wait_for_cancel(*args, cancelled=None, progress=None, **kwargs):
            progress("waiting")
            waiting.set()
            cancelled.wait(10)
            raise TransferInterrupted("waiting", RuntimeError("Stopped waiting for a reply."))

        self.replace(app, "send_js", wait_for_cancel)
        self.replace(app.messagebox, "askyesno", lambda *args, **kwargs: True)
        self.gui.inject_payload_path.set(str(self.payload_file()))
        self.gui.send_payload()
        self.wait_until(waiting.is_set)
        self.wait_until(lambda: self.gui.inject_status["text"] == "WAITING FOR REPLY…")
        self.assertEqual(str(self.gui.inject_cancel_button["state"]), "normal")
        self.gui.cancel_injector()
        self.wait_until_idle()
        self.assertEqual(self.gui.inject_status["text"], "SENT · NO REPLY")
        self.assertEqual(str(self.gui.inject_cancel_button["state"]), "disabled")

    def test_an_absent_loader_is_waiting_rather_than_a_failure(self):
        app = load_gui()
        self.replace(app, "check_loader", lambda *args, **kwargs: False)
        self.gui.check_injector()
        self.wait_until_idle()
        self.assertEqual(self.gui.inject_status["text"], "NO LOADER YET")
        self.assertEqual(self.history()[0]["outcome"], "absent")

    def test_guide_and_injector_hint_follow_the_setup(self):
        self.gui.refresh_setup()
        self.wait_until_idle()
        self.assertIn("Run full sequence", self.gui.router_status["text"])
        self.assertIn("choose a .js or .py file", self.gui.inject_hint["text"])
        self.setup_rows = [(("Ethernet", "pass", ""), ("Default routes", "warn", "IPv6."),
                            ("Isolation", "pass", ""), ("Firewall", "pass", ""))]
        self.gui.inject_payload_path.set("x.js")
        self.gui.refresh_setup()
        self.wait_until_idle()
        self.assertIn("fix Default routes (CHECK)", self.gui.router_status["text"])
        self.assertIn("refuse while Default routes shows CHECK", self.gui.inject_hint["text"])

    def test_the_activity_panel_says_how_many_lines_it_dropped(self):
        app = load_gui()
        for number in range(app.MAX_VIEW_LINES + 30):
            self.gui.log(f"line {number}")
        self.wait_until(lambda: f"line {app.MAX_VIEW_LINES + 29}" in self.gui.log_view.get("1.0", "end"))
        first = self.gui.log_view.get("1.0", "2.0")
        self.assertTrue(first.startswith("["), first)
        self.assertIn("earlier line(s) removed from this view", first)
        self.assertEqual(self.gui.log_view.get("1.0", "end").count("removed from this view"), 1)

    def test_a_burst_of_log_lines_does_not_hold_back_other_events(self):
        app = load_gui()
        self.wait_until_idle()
        self.gui.backup_saved = False
        for number in range(5000):
            self.gui.log(f"burst {number}")
        self.gui.events.put(("backup_state", True))
        # One tick handles the whole burst and the event queued after it.
        self.gui.process_events()
        self.assertIs(self.gui.backup_saved, True)
        text = self.gui.log_view.get("1.0", "end")
        self.assertIn("burst 4999", text)
        self.assertNotIn("burst 0\n", text)
        self.assertLessEqual(int(self.gui.log_view.index("end-1c").split(".")[0]), app.MAX_VIEW_LINES + 2)

    def test_a_dns_burst_queues_one_activity_event_and_counts_every_request(self):
        import queue

        app = load_gui()
        events = queue.Queue()
        tally = app.ActivityTally("session", events)

        def burst():
            for _ in range(500):
                tally.blocked("a.example", 1, "BLOCKED", "12:00:00")
                tally.console("dns", "12:00:00")

        workers = [threading.Thread(target=burst) for _ in range(8)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()
        self.assertEqual(events.qsize(), 1)
        first_seen, answered, blocked = tally.take()
        self.assertEqual((first_seen, answered["dns"], blocked[("a.example", 1)]["count"]),
                         ({"dns": "12:00:00"}, 4000, 4000))
        tally.console("http", "12:00:01")
        self.assertEqual(events.qsize(), 2)

    def test_requests_seen_while_the_server_stops_are_in_the_summary(self):
        import queue

        app = load_gui()
        session = self.gui.session = object()
        tally = self.gui.activity_tally = app.ActivityTally(session, queue.Queue())  # never processed
        tally.blocked("x.example", 1, "BLOCKED", "12:00:01")

        class ClosingResponders:
            def close(self):
                # The console keeps asking until the listeners are really closed.
                for _ in range(2):
                    tally.blocked("x.example", 1, "BLOCKED", "12:00:02")

        self.gui.responders = ClosingResponders()
        self.gui.stop()
        self.wait_until(lambda: "x.example (A) - 3 requests, last 12:00:02" in self.gui.log_view.get("1.0", "end"))
        self.assertIsNone(self.gui.activity_tally)

    def test_closing_still_writes_the_last_lines_to_the_session_log(self):
        self.wait_until_idle()
        written, closed = [], []
        self.gui.log_file = mock.Mock(write=written.append, close=lambda: closed.append(True))
        self.replace(self.gui.root, "destroy", lambda: None)
        self.gui.unwritten_lines = [("12:00:00", "taken off the queue this tick")]
        self.gui.log("logged after that")
        self.assertTrue(self.gui.finish_close())
        text = "".join(written)
        self.assertIn("12:00:00  taken off the queue this tick", text)
        self.assertIn("logged after that", text)
        self.assertEqual((closed, self.gui.log_file), ([True], None))

    def test_an_unreadable_payload_library_refuses_to_send(self):
        import switch2_payloads

        app = load_gui()
        switch2_payloads.library_file().parent.mkdir(parents=True, exist_ok=True)
        switch2_payloads.library_file().write_text("{ broken", encoding="utf-8")
        self.replace(app.messagebox, "askyesno", lambda *args, **kwargs: self.fail("must not ask to send"))
        self.gui.inject_payload_path.set(str(self.payload_file()))
        self.gui.send_payload()
        self.assertEqual(self.gui.inject_status["text"], "LIBRARY UNREADABLE")
        self.wait_until(lambda: "nothing was sent" in self.gui.log_view.get("1.0", "end"))
        self.assertNotIn("inject_send", self.gui.pending)

    def test_firmware_versions_are_compared_by_number(self):
        app = load_gui()
        for declared, entered, same in (("20.4", "20.4.0", True), ("v20.4.0", "20.4.0", True),
                                        ("4.0", "20.4.0", False), ("20.5.0", "20.4.0", False),
                                        ("beta", "BETA", True), ("beta", "20.4.0", False)):
            with self.subTest(declared=declared, entered=entered):
                self.assertIs(app.same_version(declared, entered), same)

    def test_activity_from_an_earlier_server_session_is_ignored(self):
        import queue

        app = load_gui()
        old = app.ActivityTally(object(), queue.Queue())
        old.blocked("x.example", 1, "BLOCKED", "12:00:01")
        old.console("dns", "12:00:01")
        self.gui.session = object()
        self.gui.merge_activity(old)
        self.assertEqual((self.gui.blocked_dns, self.gui.wired_test_times), ({}, {}))
        self.assertEqual((self.gui.answered_count, self.gui.blocked_count), (0, 0))

    def test_the_activity_panel_counts_answered_and_blocked_requests(self):
        import queue

        app = load_gui()
        session = self.gui.session = object()
        tally = self.gui.activity_tally = app.ActivityTally(session, queue.Queue())
        tally.console("dns", "12:00:00")
        tally.console("http", "12:00:00")
        tally.blocked("x.example", 1, "BLOCKED", "12:00:01")
        tally.blocked("x.example", 1, "BLOCKED", "12:00:02")
        self.gui.merge_activity(tally)
        self.assertEqual((self.gui.answered_count, self.gui.blocked_count), (2, 2))
        self.assertEqual(self.gui.activity_counts["text"], "Answered 2 · Blocked 2")

    def test_gather_diagnostics_combines_system_responder_and_manual(self):
        app = load_gui()
        preflight_rows = (("Ethernet", "pass", "up"), ("Firewall", "warn", "missing"))

        def fake_checks(host, dns, http, log, *, cancelled=None, on_result=None):
            on_result(True, "DNS answer", "127.0.0.1")
            on_result(False, "HTTP reply", "boom")
            return False

        with mock.patch.object(app, "run_preflight", return_value=preflight_rows), \
                mock.patch.object(app, "run_checks", fake_checks):
            rows = app.gather_diagnostics("127.0.0.1", "127.0.0.1", 24, False, None, 5353, 8080, True)
        self.assertEqual([group for group, *_ in rows],
                         ["system", "system", "responder", "responder", "manual"])
        self.assertEqual(rows[0], ("system", "Ethernet", "pass", "up"))
        self.assertEqual(rows[2], ("responder", "DNS answer", "pass", "127.0.0.1"))
        self.assertEqual(rows[3][2], "fail")
        self.assertEqual(rows[-1][0], "manual")

    def test_gather_diagnostics_without_a_running_server_prompts_to_start(self):
        app = load_gui()
        with mock.patch.object(app, "run_preflight", return_value=()), \
                mock.patch.object(app, "run_checks", side_effect=AssertionError("must not run")):
            rows = app.gather_diagnostics("127.0.0.1", "127.0.0.1", 24, False, None, 5353, 8080, False)
        self.assertEqual([group for group, *_ in rows], ["responder", "manual"])
        self.assertEqual(rows[0][2], "unknown")

    def test_export_preview_redacts_by_default(self):
        from switch2_tool_dialogs import ExportPreviewDialog

        text = "C:\\Users\\Dana\\x.log token=abc"
        dialog = ExportPreviewDialog(self.root, "Export", lambda redacted: (
            __import__("switch2_log_utils").redact(text) if redacted else text, 3))
        self.assertNotIn("Dana", dialog.text)
        self.assertIn("3 older line(s) left out", dialog.summary["text"])
        dialog.redacted.set(False)
        self.assertIn("Dana", dialog.text)
        dialog.dismiss()

    def test_full_sequence_is_recorded_in_history(self):
        self.gui.run_sequence()
        self.wait_until(lambda: "Full sequence finished." in self.gui.log_view.get("1.0", "end"))
        self.wait_until_idle()
        record = next(record for record in self.history() if record["kind"] == "full_sequence")
        self.assertEqual(record["outcome"], "completed")
        self.assertEqual([stage["stage"] for stage in record["stages"]],
                         ["firewall rules added", "server started", "PC self-test passed"])
        self.gui.stop()
        self.wait_until_idle()

    def test_history_dialog_lists_and_filters_records(self):
        from switch2_tool_dialogs import HistoryDialog

        app = load_gui()
        self.replace(app, "check_loader", lambda *args, **kwargs: False)
        self.gui.check_injector()
        self.wait_until_idle()
        dialog = HistoryDialog(self.root, self.gui)
        self.assertEqual(dialog.list.size(), 1)
        dialog.date.set("1999-01-01")
        dialog.apply_filters()
        self.assertEqual(dialog.list.size(), 0)
        dialog.dismiss()

    def test_smoke_test_writes_its_result_without_a_window(self):
        app = load_gui()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        output = Path(folder.name, "smoke.json")
        self.assertEqual(app.smoke_test(output), 0)
        result = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual((result["resources"], result["tk"], result["build"]), ("ok", "ok", BUILD_ID))

    def test_after_restore_the_status_names_the_dns_state(self):
        from switch2_preflight import LanIPv4Status

        app = load_gui()
        cases = (
            (("192.168.0.1",), app.RESTORE_READY, "192.168.0.1"),
            ((), app.RESTORE_NO_DNS, "no DNS server listed"),
        )
        for dns, state, text in cases:
            with self.subTest(dns=dns):
                self.gui.router_watch = threading.Event()
                status = LanIPv4Status(ADAPTER_ID.lower(), "Ethernet", "192.168.0.10", "192.168.0.1", True,
                                       True, True, dns)
                self.gui.show_lan_ipv4(self.gui.ip_generation, time.monotonic(), status)
                self.assertEqual(self.gui.restore_state, state)
                self.assertIn(text, self.gui.router_status["text"])
                self.assertIn(f"Restore state:   {state}", self.gui.build_diagnostics_report())
                self.gui.stop_router_watch()

    def test_a_failed_restore_is_named_and_keeps_the_backup_message(self):
        app = load_gui()
        self.replace(app, "run_lan", lambda action, adapter_id, log, **options: (
            log("Restoring the adapter's previous IPv4 settings…"),
            log("Windows could not restore the IPv4 settings. The backup is still available."), "failed")[-1])
        dialog = self.open_lan_with_two_adapters()
        dialog.choice.current(1)
        dialog.submit("restore")
        self.wait_until(lambda: "lan" not in self.gui.pending)
        self.assertEqual(self.gui.restore_state, app.RESTORE_FAILED)
        self.assertIn("backup is still available", dialog.feedback["text"])
        self.gui.dismiss_lan_settings()
        self.wait_until_idle()

    def restore_with_firewall_rules(self, rules_active, lan_result="ready", action="restore"):
        app = load_gui()
        self.replace(app, "run_lan", lambda action, adapter_id, log, **options: lan_result)
        dialog = self.open_lan_with_two_adapters()
        self.wait_until_idle()
        self.gui.firewall_rules_active = rules_active
        self.firewall_calls.clear()
        dialog.choice.current(1)
        dialog.submit(action)
        self.wait_until(lambda: "lan" not in self.gui.pending)
        self.wait_until(lambda: "firewall" not in self.gui.pending)
        self.gui.dismiss_lan_settings()
        self.wait_until_idle()
        return [call for call, _alias in self.firewall_calls]

    def test_a_successful_restore_also_removes_the_firewall_rules(self):
        self.assertEqual(self.restore_with_firewall_rules(True), ["remove"])
        self.assertIn("Removing the app's firewall rules too", self.gui.log_view.get("1.0", "end"))
        self.assertEqual(self.gui.firewall_status["text"], "Firewall rules removed.")

    def test_restore_removes_rules_whose_state_could_not_be_read(self):
        self.assertEqual(self.restore_with_firewall_rules(None), ["remove"])

    def test_restore_leaves_the_firewall_alone_when_no_rules_are_installed(self):
        self.assertEqual(self.restore_with_firewall_rules(False), [])

    def test_a_failed_restore_or_an_apply_keeps_the_firewall_rules(self):
        self.assertEqual(self.restore_with_firewall_rules(True, lan_result="failed"), [])
        self.assertEqual(self.restore_with_firewall_rules(True, action="apply"), [])

    def test_dual_network_restore_touches_only_the_offline_adapter(self):
        app = load_gui()
        requests = []
        self.replace(app, "run_lan", lambda action, adapter_id, log, **options: (
            requests.append((action, adapter_id, options.get("refuse_internet_adapter"))), "ready")[-1])
        self.gui.dual_network = True
        dialog = self.open_lan_with_two_adapters()
        dialog.choice.current(1)  # the offline USB adapter; Ethernet carries the internet
        dialog.submit("restore")
        self.wait_until(lambda: "lan" not in self.gui.pending)
        self.assertEqual(requests, [("restore", "75d0d78a-28cd-43a3-82dc-5e8218a02315", True)])
        self.assertEqual(self.adapter_requests, [])  # no adapter was disabled or enabled
        self.gui.dismiss_lan_settings()
        self.wait_until_idle()

    def test_history_records_which_adapter_a_send_used(self):
        from switch2_demo import LoopbackLoader
        from switch2_preflight import LanIPv4Status

        loader = LoopbackLoader().start()
        self.addCleanup(loader.close)
        self.gui.lan_adapter_id = ADAPTER_ID.lower()
        self.gui.lan_ipv4 = LanIPv4Status(ADAPTER_ID.lower(), "USB Ethernet", self.gui.host, None, False)
        self.gui.inject_target_port.set(str(loader.port))
        self.send_and_wait(self.payload_file())
        context = self.history()[0]["context"]
        self.assertEqual((context["adapter"], context["adapter_id"], context["source"]),
                         ("USB Ethernet", ADAPTER_ID.lower(), self.gui.host))

    def test_history_dialog_pages_long_lists(self):
        import switch2_tool_dialogs
        from switch2_history import Attempt, append_record

        for _ in range(7):
            append_record(Attempt("loader_check", build="b").finish("absent"))
        self.replace(switch2_tool_dialogs, "HISTORY_PAGE_SIZE", 3)
        dialog = switch2_tool_dialogs.HistoryDialog(self.root, self.gui)
        self.assertEqual((dialog.list.size(), dialog.page_label["text"]), (3, "Page 1 of 3"))
        self.assertEqual(str(dialog.previous_button["state"]), "disabled")
        dialog.turn(1)
        dialog.turn(1)
        self.assertEqual((dialog.list.size(), dialog.page_label["text"]), (1, "Page 3 of 3"))
        self.assertEqual(str(dialog.next_button["state"]), "disabled")
        dialog.dismiss()

    def test_a_link_change_rechecks_a_watched_session_at_once(self):
        app = load_gui()
        self.replace(app, "ISOLATION_CHECK_INTERVAL", 3600)  # only the link change can trigger it
        self.gui.strict_offline = True
        unreadable = (("Ethernet", "unknown", "Unable to read."), ("Default routes", "pass", ""),
                      ("Isolation", "pass", ""), ("Firewall", "pass", ""))
        self.gui.start()
        self.wait_until(lambda: self.gui.status["text"] == "SERVER RUNNING" and not self.gui.pending)
        self.setup_rows = [unreadable]
        self.gui.events.put(("link", False))
        self.wait_until(lambda: self.gui.status["text"] == "SERVER STOPPED" and not self.gui.pending)
        self.assertIn("Ethernet: Unable to read.", self.gui.log_view.get("1.0", "end"))

    def test_console_details_are_saved_and_shown_as_declared(self):
        import switch2_payloads

        dialog = self.open_advanced()
        dialog.firmware_var.set("20.4.0")
        dialog.apply()
        self.assertEqual(json.loads(self.prefs_file.read_text(encoding="utf-8"))["console"]["firmware"], "20.4.0")
        payload = self.payload_file()
        switch2_payloads.save_library((switch2_payloads.PayloadEntry(
            path=str(payload), name="New", requires_firmware="21.0.0"),))
        self.gui.inject_payload_path.set(str(payload))
        self.assertIn("declares firmware 21.0.0, but you entered 20.4.0", self.gui.inject_hint["text"])
        questions = self.send_and_wait(payload, confirm=False)
        self.assertIn("Your console, as you entered it (not verified): firmware 20.4.0", questions[0])
        self.assertIn("Neither is verified", questions[0])

    def test_console_details_refuse_odd_text(self):
        dialog = self.open_advanced()
        dialog.loader_var.set("x" * 80)
        dialog.apply()
        self.assertIn("under 64 characters", dialog.feedback["text"])
        dialog.dismiss()

    def show_clear_state(self, lan_state, backup):
        self.gui.firewall_rules_active = False
        self.gui.lan_ipv4 = lan_state
        self.gui.backup_saved = backup
        self.gui.refresh_cleanup_banner()
        return self.gui.cleanup_banner["text"] if self.gui.cleanup_banner.winfo_manager() else ""

    def test_all_clear_needs_a_confirmed_lan_reading(self):
        # Finding 8: an unknown LAN state used to show "Safe to reconnect".
        from switch2_preflight import LanIPv4Status

        restored = LanIPv4Status(ADAPTER_ID.lower(), "Ethernet", "192.168.0.10", "192.168.0.1", True)
        self.assertIn("All clear", self.show_clear_state(restored, False))
        self.assertIn("Unable to verify Ethernet settings", self.show_clear_state(None, False))
        self.assertIn("Unable to verify Ethernet settings", self.show_clear_state(restored, None))
        self.assertEqual(self.show_clear_state(restored, True), "")

    def test_injector_refuses_when_the_route_to_the_switch_is_not_the_offline_adapter(self):
        app = load_gui()
        self.replace(app, "check_target_route", lambda host, prefix, target: (
            "fail", "Windows would reach 127.0.0.1 through VPN.", None))
        self.gui.check_injector()
        self.wait_until_idle()
        self.wait_until(lambda: "Route to 127.0.0.1: fail" in self.gui.log_view.get("1.0", "end"))
        self.assertEqual(self.gui.inject_status["text"], "CHECK FAILED")

    def test_dual_network_mode_ties_firewall_rules_to_the_offline_adapter(self):
        from switch2_preflight import LanIPv4Status

        self.gui.dual_network = True
        self.gui.firewall("add")
        self.wait_until_idle()
        self.assertEqual(self.firewall_calls, [])
        self.wait_until(lambda: "apply the CIVSWITCH LAN profile" in self.gui.log_view.get("1.0", "end"))
        self.gui.lan_ipv4 = LanIPv4Status(ADAPTER_ID.lower(), "USB Ethernet", self.gui.host, None, False)
        self.gui.firewall("add")
        self.wait_until_idle()
        self.assertEqual(self.firewall_calls, [("add", "USB Ethernet")])

    def open_lan_with_two_adapters(self):
        from switch2_lan import LanAdapter

        self.gui.open_lan_settings()
        dialog = self.gui.lan_dialog
        self.wait_until(lambda: "lan_adapters" not in self.gui.pending)
        dialog.show_adapters((
            LanAdapter(ADAPTER_ID.lower(), "Ethernet", "Up", False, carries_internet=True),
            LanAdapter("75d0d78a-28cd-43a3-82dc-5e8218a02315", "USB Ethernet", "Up", False, carries_internet=False),
        ))
        return dialog

    def test_lan_dialog_allows_apply_on_an_adapter_with_a_gateway_in_normal_mode(self):
        dialog = self.open_lan_with_two_adapters()
        dialog.choice.current(0)
        dialog.update_controls()
        self.assertEqual(str(dialog.apply["state"]), "normal")
        self.assertNotIn("internet connection", dialog.adapter_status["text"])
        self.gui.dismiss_lan_settings()
        self.wait_until_idle()

    def test_lan_dialog_refuses_the_internet_adapter_in_dual_network_mode(self):
        self.gui.dual_network = True
        dialog = self.open_lan_with_two_adapters()
        dialog.choice.current(0)
        dialog.update_controls()
        self.assertEqual(str(dialog.apply["state"]), "disabled")
        self.assertIn("carries your internet connection", dialog.adapter_status["text"])
        dialog.choice.current(1)
        dialog.update_controls()
        self.assertEqual(str(dialog.apply["state"]), "normal")
        self.gui.dismiss_lan_settings()
        self.wait_until_idle()

    def test_second_disable_click_is_ignored_while_the_first_is_running(self):
        self.gui.open_other_adapters()
        self.wait_until_idle()
        dialog = self.gui.adapters_dialog
        dialog.toggle(ADAPTER_ID, "Wi-Fi", "disable")
        dialog.toggle(ADAPTER_ID, "Wi-Fi", "disable")
        self.wait_until_idle()
        self.assertEqual(self.adapter_requests, ["disable"])
        self.assertEqual(self.gui.toggled_adapters, {ADAPTER_ID: "Wi-Fi"})

    def test_link_down_runs_one_setup_check_at_once(self):
        before = self.setup_checks
        self.gui.events.put(("link", False))
        self.wait_until(lambda: self.setup_checks == before + 1)
        self.wait_until_idle()
        self.assertEqual(self.setup_checks, before + 1)

    def test_link_up_runs_one_setup_check_once_windows_has_settled(self):
        before = self.setup_checks
        self.gui.events.put(("link", True))
        self.wait_until(lambda: self.gui.link_refresh_timer is not None)
        self.assertEqual(self.setup_checks, before)
        self.wait_until(lambda: self.setup_checks == before + 1)
        self.wait_until_idle()
        self.assertEqual(self.setup_checks, before + 1)

    def test_link_change_during_a_lan_request_leaves_the_check_to_the_lan_dialog(self):
        before = self.setup_checks
        self.gui.pending.add("lan")
        self.gui.events.put(("link", False))
        self.wait_until(self.gui.events.empty)
        self.root.update()
        self.gui.pending.remove("lan")
        self.assertEqual(self.setup_checks, before)

    def test_switch_answering_and_going_quiet_are_each_logged_once(self):
        reachable = "Switch 2 reachable at 127.0.0.1."
        lost = "Switch 2 no longer answers at 127.0.0.1."
        self.wait_until(self.gui.switch_probe_wanted.is_set)
        self.switch_answers.set()
        self.wait_until(lambda: reachable in self.gui.log_view.get("1.0", "end"))
        self.wait_until_probed(6)
        self.switch_answers.clear()
        self.wait_until(lambda: lost in self.gui.log_view.get("1.0", "end"))
        self.wait_until_probed(6)
        log = self.gui.log_view.get("1.0", "end")
        self.assertEqual(log.count(reachable), 1)
        self.assertEqual(log.count(lost), 1)
        self.assertEqual(self.tagged_lines("link_up"), [reachable + "\n"])
        self.assertEqual(self.tagged_lines("link_down"), [lost + "\n"])
        self.assertEqual(set(self.probes), {"127.0.0.1"})

    def test_disabled_buttons_look_disabled_and_repaint_when_enabled(self):
        import switch2_dialogs

        button = self.gui.stop_button
        self.assertEqual(str(button["state"]), "disabled")
        self.assertEqual(str(button["bg"]), switch2_dialogs.BUTTON_DISABLED)
        button.configure(state="normal")
        self.assertEqual(str(button["bg"]), switch2_dialogs.BUTTON)
        self.assertEqual(str(self.gui.start_button["bg"]), switch2_dialogs.ACCENT)

    def test_setup_rows_show_a_symbol_and_a_coloured_pill(self):
        from switch2_theme_enhanced import PILL

        self.gui.refresh_setup()
        self.wait_until_idle()
        state, _detail = self.gui.setup_rows["Ethernet"]
        self.assertEqual(state["text"], "OK")
        self.assertEqual((str(state["fg"]), str(state["bg"])), PILL["pass"])
        self.assertEqual(self.gui.setup_icons["Ethernet"]["text"], "✓")

    def test_injector_refused_by_the_offline_check_says_nothing_was_sent(self):
        app = load_gui()
        rows = (("Ethernet", "pass", ""), ("Default routes", "warn", "IPv6 on Ethernet."),
                ("Isolation", "pass", ""), ("Firewall", "pass", ""))
        self.replace(app, "run_preflight", lambda *args, **kwargs: rows)
        self.replace(app.messagebox, "askyesno", lambda *args, **kwargs: True)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        payload = Path(folder.name, "test.js")
        payload.write_text("log('hi')", encoding="utf-8")
        self.gui.inject_payload_path.set(str(payload))
        self.gui.send_payload()
        self.wait_until_idle()
        self.wait_until(lambda: "Nothing was sent." in self.gui.log_view.get("1.0", "end"))
        log = self.gui.log_view.get("1.0", "end")
        self.assertIn("Offline check failed (Default routes: warn)", log)
        self.assertNotIn("may still have run", log)
        self.assertEqual(self.gui.inject_status["text"], "NOT SENT")

    def open_advanced(self):
        self.gui.open_advanced_settings()
        return self.gui.advanced_dialog

    @staticmethod
    def set_profile_fields(dialog, pc_ip, switch_ip, prefix):
        dialog.pc_ip_var.set(pc_ip)
        dialog.switch_ip_var.set(switch_ip)
        dialog.prefix_var.set(str(prefix))

    def test_firewall_rules_are_scoped_to_the_profile_in_use(self):
        self.gui.firewall("add")
        self.wait_until_idle()
        self.assertEqual(self.firewall_scopes, [(self.gui.host, self.gui.switch_ip)])

    def test_saving_a_new_lan_profile_waits_for_a_restart(self):
        dialog = self.open_advanced()
        self.set_profile_fields(dialog, "10.0.0.1", "10.0.0.2", 24)
        dialog.apply()
        self.assertIsNone(self.gui.advanced_dialog)
        saved = json.loads(self.prefs_file.read_text(encoding="utf-8"))["lan_profile"]
        self.assertEqual(saved, {"pc_ip": "10.0.0.1", "switch_ip": "10.0.0.2", "prefix": 24})
        self.assertEqual(self.gui.host, "127.0.0.1")
        self.wait_until(lambda: "Restart the app to use it" in self.gui.log_view.get("1.0", "end"))

    def test_reopening_advanced_settings_shows_the_saved_profile(self):
        dialog = self.open_advanced()
        self.set_profile_fields(dialog, "10.0.0.1", "10.0.0.2", 24)
        dialog.apply()
        dialog = self.open_advanced()
        self.assertEqual((dialog.pc_ip_var.get(), dialog.switch_ip_var.get(), dialog.prefix_var.get()),
                         ("10.0.0.1", "10.0.0.2", "24"))
        dialog.dismiss()

    def test_profile_change_is_refused_while_the_profile_is_applied(self):
        self.profile_applied = True
        dialog = self.open_advanced()
        self.set_profile_fields(dialog, "10.0.0.1", "10.0.0.2", 24)
        dialog.apply()
        self.assertIn("Restore the adapter's previous settings", dialog.feedback["text"])
        self.assertFalse(self.prefs_file.exists())
        self.assertIs(self.gui.advanced_dialog, dialog)
        dialog.dismiss()

    def test_profile_change_is_refused_when_windows_cannot_confirm_it_is_restored(self):
        self.profile_applied = None
        dialog = self.open_advanced()
        self.set_profile_fields(dialog, "10.0.0.1", "10.0.0.2", 24)
        dialog.apply()
        self.assertIn("could not confirm", dialog.feedback["text"])
        self.assertFalse(self.prefs_file.exists())
        dialog.dismiss()

    def test_profile_change_is_refused_while_firewall_rules_are_installed(self):
        self.gui.firewall_rules_active = True
        dialog = self.open_advanced()
        self.set_profile_fields(dialog, "10.0.0.1", "10.0.0.2", 24)
        dialog.apply()
        self.assertIn("Remove the firewall rules first", dialog.feedback["text"])
        self.assertFalse(self.prefs_file.exists())
        dialog.dismiss()

    def test_firewall_rules_open_the_configured_listener_ports(self):
        self.gui.firewall_rules_active = False
        dialog = self.open_advanced()
        dialog.dns_var.set("5353")
        dialog.http_var.set("8080")
        dialog.apply()
        self.gui.firewall("add")
        self.wait_until_idle()
        self.assertEqual(self.firewall_ports, [{"dns_port": 5353, "http_port": 8080}])

    def test_ports_cannot_change_under_installed_firewall_rules(self):
        for active in (True, None):
            with self.subTest(active=active):
                self.gui.firewall_rules_active = active
                ports = (self.gui.dns_port, self.gui.http_port)
                dialog = self.open_advanced()
                dialog.dns_var.set("5353")
                dialog.apply()
                self.assertIn("Remove the firewall rules first", dialog.feedback["text"])
                self.assertEqual((self.gui.dns_port, self.gui.http_port), ports)
                dialog.dismiss()

    def test_a_refused_apply_changes_no_other_setting(self):
        dialog = self.open_advanced()
        ports = (self.gui.dns_port, self.gui.http_port)
        dialog.dns_var.set("5353")
        self.set_profile_fields(dialog, "192.168.77.1", "192.168.78.2", 24)
        dialog.apply()
        self.assertIn("subnet", dialog.feedback["text"])
        self.assertEqual((self.gui.dns_port, self.gui.http_port), ports)
        self.assertFalse(self.prefs_file.exists())
        dialog.dismiss()


@unittest.skipUnless(WINDOWS, "the GUI is Windows-only")
class DemoModeTests(unittest.TestCase):
    """The whole demo flow against simulated readings and the loopback loader."""

    def setUp(self):
        import tkinter as tk

        import switch2_config
        import switch2_demo
        import switch2_dialogs
        import switch2_link

        app = load_gui()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for target, name, value in (
                (switch2_config, "PREFS_FILE", Path(folder.name, "prefs.json")),
                (switch2_dialogs, "show_dialog", lambda window, root: None),
                (switch2_link, "LINK_POLL_INTERVAL", 0.02),
                (switch2_link, "PROBE_INTERVAL", 0.02),
                (app, "build_id", lambda: BUILD_ID)):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        environment = mock.patch.dict(os.environ, {"LOCALAPPDATA": str(Path(folder.name, "appdata"))})
        environment.start()
        self.addCleanup(environment.stop)
        # install() rewrites module globals; put every one of them back afterwards.
        for module, names in ((switch2_dialogs, ("any_backup_saved", "list_other_adapters_with_default_route",
                                                 "run_adapter_action")),
                              (switch2_link, ("read_wired_links", "ping"))):
            for name in names:
                patcher = mock.patch.object(module, name, getattr(module, name))
                patcher.start()
                self.addCleanup(patcher.stop)
        globals_patch = mock.patch.dict(app.__dict__)
        globals_patch.start()
        self.addCleanup(globals_patch.stop)
        self.loader = switch2_demo.install(app.__dict__, "127.0.0.1")
        self.addCleanup(self.loader.close)
        self.errors = []
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.report_callback_exception = lambda kind, error, trace: self.errors.append(error)
        self.gui = app.SwitchGui(self.root, host="127.0.0.1", switch_ip="127.0.0.1",
                                 dns_port=free_port(socket.SOCK_DGRAM), http_port=free_port(socket.SOCK_STREAM),
                                 demo=True, loader_port=self.loader.port)
        self.gui.diagnostic_enabled = False
        self.addCleanup(self.close_window)

    def close_window(self):
        self.gui.link_watch_stop.set()
        if self.gui.responders is not None:
            self.gui.responders.close()
        if self.gui.log_file is not None:
            self.gui.log_file.close()
        for timer in self.root.tk.splitlist(self.root.tk.call("after", "info")):
            self.root.after_cancel(timer)
        self.root.destroy()

    def wait_until(self, done, timeout=10):
        deadline = time.monotonic() + timeout
        while not done():
            if self.errors:
                raise self.errors[0]
            self.assertLess(time.monotonic(), deadline, "timed out waiting for the window")
            self.root.update()
            time.sleep(0.01)

    def log_text(self):
        return self.gui.log_view.get("1.0", "end")

    def test_demo_runs_apply_sequence_and_send_without_touching_windows(self):
        from switch2_history import load_records

        self.assertIn("DEMO", self.root.title())
        self.wait_until(lambda: not self.gui.pending)
        self.assertEqual(self.gui.setup_rows["Ethernet"][0]["text"], "FIX")
        self.assertIn("(simulated)", self.gui.setup_rows["Ethernet"][1]["text"])

        self.gui.open_lan_settings()
        self.wait_until(lambda: not self.gui.pending)
        dialog = self.gui.lan_dialog
        dialog.choice.current(0)
        dialog.update_controls()
        dialog.submit("apply")
        self.wait_until(lambda: not self.gui.pending)
        self.gui.dismiss_lan_settings()
        self.wait_until(lambda: not self.gui.pending)
        self.assertEqual(self.gui.setup_rows["Ethernet"][0]["text"], "OK")

        self.gui.run_sequence()
        self.wait_until(lambda: "Full sequence finished." in self.log_text())
        self.wait_until(lambda: not self.gui.pending)

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        payload = Path(folder.name, "demo.js")
        payload.write_text("log('demo')", encoding="utf-8")
        self.gui.inject_payload_path.set(str(payload))
        with mock.patch.object(load_gui().messagebox, "askyesno", return_value=True):
            self.gui.send_payload()
            self.wait_until(lambda: not self.gui.pending)
        self.assertEqual(self.gui.inject_status["text"], "SENT · REPLY")
        self.wait_until(lambda: "Demo loader (simulated)" in self.log_text())
        self.assertEqual(self.loader.received, [b"log('demo')"])
        kinds = {record["kind"] for record in load_records(demo=True)}
        self.assertTrue({"lan_apply", "full_sequence", "payload_send"} <= kinds)
        self.assertEqual(load_records(demo=False), [])
        self.gui.stop()
        self.wait_until(lambda: not self.gui.pending)


if __name__ == "__main__":
    unittest.main()
