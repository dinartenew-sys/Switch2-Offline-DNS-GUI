"""Offline tests for the PC-side features: the payload library and digests, attempt
history, bounded logs and redaction, the packaged-resource manifest, transfer stages,
and the demo loader. Everything runs in temporary folders and on 127.0.0.1.

Run from the app folder:  python -m unittest discover -s tests
"""
import hashlib
import json
import socket
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import switch2_history  # noqa: E402
import switch2_log_utils  # noqa: E402
import switch2_payloads  # noqa: E402
import switch2_resources  # noqa: E402
from switch2_demo import LoopbackLoader  # noqa: E402
from switch2_injector import TransferInterrupted, send_js  # noqa: E402


class TemporaryFolder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)


class PayloadLibraryTests(TemporaryFolder):
    def test_entries_round_trip_with_favourites_first(self):
        library = self.folder / "library.json"
        entries = switch2_payloads.upsert((), switch2_payloads.PayloadEntry(path="C:/p/b.js", name="Beta"))
        entries = switch2_payloads.upsert(entries, switch2_payloads.PayloadEntry(
            path="C:/p/a.js", name="Alpha", version="1.2", favourite=True, requires_firmware="20.4.0"))
        self.assertTrue(switch2_payloads.save_library(entries, library))
        loaded = switch2_payloads.load_library(library)
        self.assertEqual([entry.name for entry in loaded], ["Alpha", "Beta"])
        self.assertEqual(loaded[0].requires_firmware, "20.4.0")

    def test_imported_metadata_is_plain_data_only(self):
        library = self.folder / "library.json"
        library.write_text(json.dumps({"payloads": [
            {"path": "C:/p/a.js", "name": {"__class__": "os.system"}, "favourite": "yes", "run": "calc.exe",
             "expected_sha256": "not-a-digest"},
            {"name": "no path"},
            "junk",
        ]}), encoding="utf-8")
        (entry,) = switch2_payloads.load_library(library)
        self.assertEqual((entry.name, entry.favourite, entry.expected_sha256), ("", False, ""))
        self.assertFalse(hasattr(entry, "run"))

    def test_unreadable_library_gives_no_entries(self):
        (self.folder / "library.json").write_text("{ broken", encoding="utf-8")
        self.assertEqual(switch2_payloads.load_library(self.folder / "library.json"), ())

    def test_read_library_tells_a_missing_file_from_an_unreadable_one(self):
        library = self.folder / "library.json"
        self.assertEqual(switch2_payloads.read_library(library), ((), None))
        for text in ("{ broken", "[1, 2]", '{"payloads": "x"}'):
            with self.subTest(text=text):
                library.write_text(text, encoding="utf-8")
                entries, problem = switch2_payloads.read_library(library)
                self.assertEqual(entries, ())
                self.assertIn(str(library), problem)

    def test_cached_library_reloads_only_when_the_file_changes(self):
        library = self.folder / "library.json"
        switch2_payloads.save_library((switch2_payloads.PayloadEntry(path="C:/P/A.js", name="A"),), library)
        with mock.patch.object(switch2_payloads, "load_library", wraps=switch2_payloads.load_library) as loads:
            first = switch2_payloads.cached_library(library)
            self.assertEqual(switch2_payloads.cached_library(library), first)
            self.assertEqual(loads.call_count, 1)
            switch2_payloads.save_library(first + (switch2_payloads.PayloadEntry(path="C:/P/B.js", name="B"),),
                                          library)
            self.assertEqual(len(switch2_payloads.cached_library(library)), 2)

    def test_upsert_replaces_the_entry_for_the_same_file(self):
        first = switch2_payloads.PayloadEntry(path="C:/P/A.js", name="old")
        entries = switch2_payloads.upsert((first,), switch2_payloads.PayloadEntry(path="c:/p/a.js", name="new"))
        self.assertEqual([entry.name for entry in entries], ["new"])
        self.assertEqual(switch2_payloads.find(entries, "C:/P/A.JS").name, "new")
        self.assertEqual(switch2_payloads.remove(entries, "c:/p/a.js"), ())

    def test_digest_is_validated_and_normalised(self):
        entry = switch2_payloads.PayloadEntry(path="a.js")
        digest = "AB" * 32
        self.assertEqual(switch2_payloads.edited(entry, expected_sha256=f" {digest} ").expected_sha256, digest.lower())
        with self.assertRaises(ValueError):
            switch2_payloads.edited(entry, expected_sha256="1234")
        with self.assertRaises(ValueError):
            switch2_payloads.edited(entry, command="x")

    def test_identity_separates_file_bytes_from_the_bytes_sent(self):
        path = self.folder / "bom.js"
        path.write_bytes(b"\xef\xbb\xbflog(1)")
        identity = switch2_payloads.identify(path, b"log(1)")
        self.assertTrue(identity.normalised)
        self.assertEqual(identity.sent_sha256, hashlib.sha256(b"log(1)").hexdigest())
        self.assertEqual(identity.file_sha256, hashlib.sha256(b"\xef\xbb\xbflog(1)").hexdigest())
        self.assertEqual((identity.file_size, identity.sent_size), (9, 6))


    def test_identity_uses_the_bytes_already_read(self):
        # The file is gone: the digests must come from the read that produced the payload.
        identity = switch2_payloads.identify(self.folder / "gone.js", b"log(1)", raw=b"\xef\xbb\xbflog(1)")
        self.assertTrue(identity.normalised)
        self.assertEqual(identity.file_sha256, hashlib.sha256(b"\xef\xbb\xbflog(1)").hexdigest())


class HistoryTests(TemporaryFolder):
    def test_first_failure_stays_the_headline(self):
        attempt = switch2_history.Attempt("lan_restore", build="b", adapter="Ethernet")
        attempt.stage("windows", "Restoring…")
        attempt.fail("Windows could not restore.")
        attempt.fail("Cleanup also failed.")
        record = attempt.finish("failed")
        self.assertEqual(record["first_failure"], "Windows could not restore.")
        self.assertEqual(record["later_errors"], ["Cleanup also failed."])
        self.assertEqual(record["context"], {"adapter": "Ethernet"})
        self.assertIn("duration_s", record)

    def test_records_round_trip_and_filter(self):
        path = self.folder / "history.jsonl"
        for kind, outcome in (("payload_send", "reply_received"), ("lan_apply", "ready"), ("payload_send", "not_sent")):
            attempt = switch2_history.Attempt(kind, build="b", target="192.168.77.2:9026")
            attempt.checks((("Ethernet", "pass", "ok"),))
            switch2_history.append_record(attempt.finish(outcome), path)
        with open(path, "a", encoding="utf-8") as file:
            file.write("not json\n")
        records = switch2_history.load_records(path)
        self.assertEqual(len(records), 3)
        self.assertEqual(records[0]["checks"][0]["name"], "Ethernet")
        today = records[0]["started"][:10]
        self.assertEqual(len(switch2_history.filter_records(records, kind="payload_send")), 2)
        self.assertEqual(len(switch2_history.filter_records(records, outcome="not_sent")), 1)
        self.assertEqual(len(switch2_history.filter_records(records, date=today)), 3)
        self.assertEqual(switch2_history.filter_records(records, date="1999-01-01"), [])
        self.assertIn("SEND JS", switch2_history.summary(records[0]).upper())

    def test_history_file_is_cut_back_past_its_size_limit(self):
        path = self.folder / "history.jsonl"
        with mock.patch.object(switch2_history, "MAX_HISTORY_BYTES", 2000), \
                mock.patch.object(switch2_history, "KEEP_RECORDS", 3):
            for _ in range(20):
                switch2_history.append_record(switch2_history.Attempt("loader_check", build="b").finish("absent"),
                                              path)
        self.assertLessEqual(len(switch2_history.load_records(path)), 3 + 6)


class RedactionTests(unittest.TestCase):
    def test_personal_paths_emails_and_credentials_are_hidden(self):
        text = (r"Session log: C:\Users\Dana Smith\AppData\Local\x.log" "\n"
                "contact me@example.com token=abc123 Authorization: Bearer eyJhbGciOi.payload\n"
                "key AKIAABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789")
        redacted = switch2_log_utils.redact(text)
        for secret in ("Dana", "me@example.com", "abc123", "eyJhbGciOi", "AKIAABCDEFGHIJKLMNOP"):
            self.assertNotIn(secret, redacted)
        self.assertIn(r"C:\Users\<user>", redacted)

    def test_payload_digests_are_kept(self):
        digest = "8dc812c66845b957988977138cd63d4feb4908092e1689d0aa4a48f55908d34f"
        self.assertIn(digest, switch2_log_utils.redact(f"SHA-256 {digest}"))

    def test_loader_replies_are_hidden_unless_asked_to_keep_them(self):
        line = "12:00:01    Loader: secret reply"
        self.assertEqual(switch2_log_utils.redact(line), "12:00:01    Loader: <loader reply hidden>")
        self.assertEqual(switch2_log_utils.redact(line, loader_replies=False), line)

    def test_exports_keep_the_newest_lines_and_count_the_rest(self):
        lines, omitted = switch2_log_utils.bounded_lines([str(n) for n in range(10)], limit=4)
        self.assertEqual((lines, omitted), (["6", "7", "8", "9"], 6))


class SessionLogTests(TemporaryFolder):
    def test_a_large_session_continues_in_a_numbered_part(self):
        with mock.patch.object(switch2_log_utils, "MAX_SEGMENT_BYTES", 100):
            log = switch2_log_utils.SessionLog(self.folder)
            for number in range(10):
                log.write(f"line {number:02} " + "x" * 20 + "\n")
            log.close()
        second = list(self.folder.glob("session-*-part2.log"))
        self.assertEqual(len(second), 1)
        self.assertTrue(second[0].read_text(encoding="utf-8").startswith("[Continued from"))
        # A part can pass the limit only by its continuation note and one line.
        self.assertTrue(all(path.stat().st_size <= 200 for path in self.folder.glob("session-*.log")))

    def test_old_sessions_and_oversized_folders_are_pruned(self):
        for day in range(25):
            (self.folder / f"session-202611{day:02}-000000.log").write_text("x" * 10, encoding="utf-8")
        with mock.patch.object(switch2_log_utils, "MAX_LOG_SESSIONS", 20):
            switch2_log_utils.prune_logs(self.folder)
        self.assertEqual(len(list(self.folder.glob("session-*.log"))), 20)
        with mock.patch.object(switch2_log_utils, "MAX_LOG_FOLDER_BYTES", 55):
            switch2_log_utils.prune_logs(self.folder)
        remaining = sorted(path.name for path in self.folder.glob("session-*.log"))
        self.assertEqual(len(remaining), 5)
        self.assertEqual(remaining[-1], "session-20261124-000000.log")


class ResourceManifestTests(TemporaryFolder):
    def make_bundle(self):
        for name in switch2_resources.REQUIRED_FILES:
            (self.folder / name).write_bytes(name.encode())
        switch2_resources.write_manifest(self.folder, self.folder / switch2_resources.MANIFEST_NAME)

    def test_a_complete_bundle_passes(self):
        self.make_bundle()
        self.assertEqual(switch2_resources.verify(self.folder, require_manifest=True), [])

    def test_missing_and_changed_helpers_are_reported(self):
        self.make_bundle()
        (self.folder / "switch2_lan.ps1").unlink()
        (self.folder / "switch2_firewall.ps1").write_text("changed", encoding="utf-8")
        problems = switch2_resources.verify(self.folder, require_manifest=True)
        self.assertIn("switch2_lan.ps1 is missing.", problems)
        self.assertIn("switch2_firewall.ps1 does not match the build manifest.", problems)

    def test_a_packaged_build_needs_its_manifest(self):
        for name in switch2_resources.REQUIRED_FILES:
            (self.folder / name).write_bytes(b"x")
        self.assertEqual(switch2_resources.verify(self.folder, require_manifest=True),
                         ["resources.json is missing from the build."])
        self.assertEqual(switch2_resources.verify(self.folder, require_manifest=False), [])

    def test_manifest_refuses_to_build_without_every_file(self):
        with self.assertRaises(FileNotFoundError):
            switch2_resources.build_manifest(self.folder)

    def test_the_source_folder_has_every_required_file(self):
        self.assertEqual(switch2_resources.verify(require_manifest=False), [])


class TransferStageTests(unittest.TestCase):
    def test_stages_are_reported_in_order_against_the_loopback_loader(self):
        loader = LoopbackLoader().start()
        self.addCleanup(loader.close)
        stages = []
        reply = send_js("127.0.0.1", loader.port, None, payload_bytes=b"log(1)", progress=stages.append,
                        reply_timeout=5)
        self.assertEqual(stages, ["connecting", "sending", "waiting"])
        self.assertEqual(reply.outcome, "reply_received")
        self.assertIn(hashlib.sha256(b"log(1)").hexdigest(), reply.text)
        self.assertIn("Nothing was executed", reply.text)
        self.assertEqual(loader.received, [b"log(1)"])

    def test_a_failure_while_sending_is_reported_as_possibly_delivered(self):
        connection = mock.MagicMock()
        connection.__enter__.return_value = connection
        connection.sendall.side_effect = ConnectionResetError("reset")
        with mock.patch("switch2_injector.connect", return_value=connection), \
                self.assertRaises(TransferInterrupted) as caught:
            send_js("127.0.0.1", 9026, None, payload_bytes=b"x")
        self.assertEqual(caught.exception.stage, "sending")

    def test_cancelling_while_waiting_does_not_claim_nothing_was_sent(self):
        server = socket.socket()
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        self.addCleanup(server.close)
        held = []
        threading.Thread(target=lambda: held.append(server.accept()[0]), daemon=True).start()
        cancelled = threading.Event()
        stages = []

        def progress(stage):
            stages.append(stage)
            if stage == "waiting":
                cancelled.set()

        with self.assertRaises(TransferInterrupted) as caught:
            send_js("127.0.0.1", server.getsockname()[1], None, payload_bytes=b"x", cancelled=cancelled,
                    progress=progress)
        self.assertEqual(caught.exception.stage, "waiting")
        for connection in held:
            connection.close()

    def test_a_refused_connection_never_reaches_the_sending_stage(self):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        stages = []
        with self.assertRaises(OSError):
            send_js("127.0.0.1", port, None, payload_bytes=b"x", progress=stages.append, connect_timeout=1)
        self.assertEqual(stages, ["connecting"])


if __name__ == "__main__":
    unittest.main()
