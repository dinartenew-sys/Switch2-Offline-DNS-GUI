"""Offline tests for the Ethernet link watcher and the Switch 2 presence probe.
Readers and the probe are fakes here. The live reads are checked only on
Windows and only for their shape: nothing touches the adapters, and the one
real echo goes to 127.0.0.1.

Run from the app folder:  python -m unittest discover -s tests
"""
import ctypes
import os
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from switch2_link import (  # noqa: E402
    ICMP_ECHO_REPLY, SwitchPresence, link_changes, link_transitions, ping, read_wired_links,
    watch_wired_links,
)

WINDOWS = os.name == "nt"
DOWN_MESSAGE = "Ethernet disconnected. Check the PC's cable and that the dock or router is on."
UP_MESSAGE = "Ethernet connected"
SWITCH_IP = "192.168.77.2"
REACHABLE = f"Switch 2 reachable at {SWITCH_IP}."
LOST = f"Switch 2 no longer answers at {SWITCH_IP}."


class LinkChangeTests(unittest.TestCase):
    def test_unplugging_reports_disconnected(self):
        self.assertEqual(link_changes({"Ethernet": True}, {"Ethernet": False}), [DOWN_MESSAGE])

    def test_plugging_in_reports_connected(self):
        self.assertEqual(link_changes({"Ethernet": False}, {"Ethernet": True}), [UP_MESSAGE])

    def test_no_change_reports_nothing(self):
        self.assertEqual(link_changes({"Ethernet": True}, {"Ethernet": True}), [])

    def test_adapter_seen_for_the_first_time_is_not_reported(self):
        self.assertEqual(link_changes({}, {"Ethernet": True}), [])

    def test_transitions_give_the_new_state_of_each_changed_adapter(self):
        previous = {"Ethernet": True, "Ethernet 2": False, "Ethernet 3": True}
        current = {"Ethernet": False, "Ethernet 2": True, "Ethernet 3": True, "Ethernet 4": True}
        self.assertEqual(link_transitions(previous, current), [False, True])


class WatchTests(unittest.TestCase):
    def scripted_read(self, states, stop):
        """A reader that returns the given states in turn, then stops the watcher."""
        def read():
            if not states:
                stop.set()
                return {"Ethernet": True}
            return states.pop(0)

        return read

    def test_each_transition_is_logged_once(self):
        states = [{"Ethernet": True}, {"Ethernet": False}, {"Ethernet": False}, {"Ethernet": True}]
        stop = threading.Event()
        lines = []

        def read():
            if not states:
                stop.set()
                return {"Ethernet": True}
            return states.pop(0)

        watch_wired_links(lines.append, stop, interval=0, read=read)
        self.assertEqual(lines, [DOWN_MESSAGE, UP_MESSAGE])

    def test_each_transition_is_passed_to_on_change(self):
        states = [{"Ethernet": True}, {"Ethernet": False}, {"Ethernet": False}, {"Ethernet": True}]
        stop = threading.Event()
        changes = []
        watch_wired_links(
            lambda line: None, stop, interval=0, read=self.scripted_read(states, stop),
            on_change=changes.append,
        )
        self.assertEqual(changes, [False, True])

    def test_unreadable_link_state_is_reported_once_and_watching_stops(self):
        lines = []

        def read():
            raise OSError(1, "no interface table")

        watch_wired_links(lines.append, threading.Event(), interval=0, read=read)
        self.assertEqual(lines, ["Could not read the Ethernet link state, so cable changes will not be logged."])

    def test_presence_is_told_each_cycle_whether_any_wired_link_is_up(self):
        states = [
            {"Ethernet": True},
            {"Ethernet": False, "Ethernet 2": True},
            {"Ethernet": False, "Ethernet 2": False},
        ]
        stop = threading.Event()
        ticks = []

        class Presence:
            def tick(self, link_up):
                ticks.append(link_up)

        watch_wired_links(
            lambda line: None, stop, interval=0, read=self.scripted_read(states, stop), presence=Presence()
        )
        self.assertEqual(ticks, [True, False, True])


class FakeClock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


class PresenceTests(unittest.TestCase):
    """Drives SwitchPresence one watcher cycle (one second) at a time with a fake
    clock, a fake probe and the GUI's 'wanted' flag, so no echo leaves the PC."""

    def setUp(self):
        self.lines = []
        self.probes = []
        self.answers = True
        self.wanted = threading.Event()
        self.wanted.set()
        self.clock = FakeClock()

        def probe(address):
            self.probes.append(address)
            return self.answers

        self.presence = SwitchPresence(
            SWITCH_IP, self.lines.append, self.wanted, probe, interval=3.0, clock=self.clock
        )

    def cycles(self, count, link_up=True):
        for _ in range(count):
            self.presence.tick(link_up)
            self.clock.now += 1.0

    def test_first_answer_is_logged_once_and_probes_keep_the_interval(self):
        self.cycles(10)
        self.assertEqual(self.lines, [REACHABLE])
        self.assertEqual(self.probes, [SWITCH_IP] * 4)

    def test_console_that_never_answers_produces_no_line(self):
        self.answers = False
        self.cycles(30)
        self.assertEqual(self.lines, [])
        self.assertEqual(len(self.probes), 10)

    def test_three_missed_probes_report_the_console_gone_once(self):
        self.cycles(1)
        self.answers = False
        self.cycles(6)
        self.assertEqual(self.lines, [REACHABLE])
        self.cycles(3)
        self.assertEqual(self.lines, [REACHABLE, LOST])
        self.cycles(30)
        self.assertEqual(self.lines, [REACHABLE, LOST])

    def test_a_single_missed_probe_is_not_reported(self):
        self.cycles(1)
        self.answers = False
        self.cycles(3)
        self.answers = True
        self.cycles(30)
        self.assertEqual(self.lines, [REACHABLE])

    def test_answering_again_after_being_lost_is_news_again(self):
        self.cycles(1)
        self.answers = False
        self.cycles(9)
        self.answers = True
        self.cycles(3)
        self.assertEqual(self.lines, [REACHABLE, LOST, REACHABLE])

    def test_no_probe_while_the_link_is_down_and_the_next_answer_is_news_again(self):
        self.cycles(1)
        self.cycles(10, link_up=False)
        self.assertEqual(len(self.probes), 1)
        self.assertEqual(self.lines, [REACHABLE])
        self.cycles(1)
        self.assertEqual(self.lines, [REACHABLE, REACHABLE])

    def test_no_probe_until_the_setup_check_wants_one(self):
        self.wanted.clear()
        self.cycles(10)
        self.assertEqual(self.probes, [])
        self.wanted.set()
        self.cycles(1)
        self.assertEqual(self.probes, [SWITCH_IP])
        self.assertEqual(self.lines, [REACHABLE])


@unittest.skipUnless(WINDOWS, "reads the Windows interface table")
class LiveReadTests(unittest.TestCase):
    def test_live_read_returns_name_to_up_flag(self):
        links = read_wired_links()
        self.assertIsInstance(links, dict)
        self.assertTrue(all(isinstance(name, str) and isinstance(up, bool) for name, up in links.items()))

    def test_echo_reply_layout_matches_the_windows_header(self):
        self.assertEqual(ctypes.sizeof(ICMP_ECHO_REPLY), 40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28)

    def test_loopback_answers_one_echo(self):
        self.assertTrue(ping("127.0.0.1"))

    def test_an_unparseable_address_is_simply_not_reachable(self):
        self.assertFalse(ping("not an address"))


if __name__ == "__main__":
    unittest.main()
