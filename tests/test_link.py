"""Offline tests for the Ethernet link watcher. The live read is checked only on
Windows, and only for its shape: it changes nothing on the adapters.

Run from the app folder:  python -m unittest discover -s tests
"""
import os
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from switch2_link import link_changes, read_wired_links, watch_wired_links  # noqa: E402

WINDOWS = os.name == "nt"
DOWN_MESSAGE = "Ethernet disconnected from Ethernet. Check the cable and that the dock is on."
UP_MESSAGE = "Ethernet connected on Ethernet."


class LinkChangeTests(unittest.TestCase):
    def test_unplugging_reports_disconnected(self):
        self.assertEqual(link_changes({"Ethernet": True}, {"Ethernet": False}), [DOWN_MESSAGE])

    def test_plugging_in_reports_connected(self):
        self.assertEqual(link_changes({"Ethernet": False}, {"Ethernet": True}), [UP_MESSAGE])

    def test_no_change_reports_nothing(self):
        self.assertEqual(link_changes({"Ethernet": True}, {"Ethernet": True}), [])

    def test_adapter_seen_for_the_first_time_is_not_reported(self):
        self.assertEqual(link_changes({}, {"Ethernet": True}), [])


class WatchTests(unittest.TestCase):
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

    def test_unreadable_link_state_is_reported_once_and_watching_stops(self):
        lines = []

        def read():
            raise OSError(1, "no interface table")

        watch_wired_links(lines.append, threading.Event(), interval=0, read=read)
        self.assertEqual(lines, ["Could not read the Ethernet link state, so cable changes will not be logged."])


@unittest.skipUnless(WINDOWS, "reads the Windows interface table")
class LiveReadTests(unittest.TestCase):
    def test_live_read_returns_name_to_up_flag(self):
        links = read_wired_links()
        self.assertIsInstance(links, dict)
        self.assertTrue(all(isinstance(name, str) and isinstance(up, bool) for name, up in links.items()))


if __name__ == "__main__":
    unittest.main()
