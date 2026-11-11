"""Offline tests for saving the Activity log. The file and message dialogs are mocked,
so no window opens and nothing is written outside a temporary folder.

Run from the app folder:  python -m unittest discover -s tests
"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from switch2_log_utils import save_log_text  # noqa: E402

LOG_UTILS = "switch2_log_utils"


class SaveLogTextTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.target = str(Path(self.folder.name) / "log.txt")

    def test_writes_each_line_and_reports_success(self):
        with mock.patch(f"{LOG_UTILS}.filedialog.asksaveasfilename", return_value=self.target), \
                mock.patch(f"{LOG_UTILS}.messagebox.showinfo") as info:
            self.assertTrue(save_log_text(["one", "two"], parent=None))
        self.assertEqual(Path(self.target).read_text(encoding="utf-8"), "one\ntwo")
        info.assert_called_once()

    def test_cancelled_dialog_writes_nothing(self):
        with mock.patch(f"{LOG_UTILS}.filedialog.asksaveasfilename", return_value=""), \
                mock.patch(f"{LOG_UTILS}.messagebox.showinfo") as info:
            self.assertFalse(save_log_text(["one"], parent=None))
        info.assert_not_called()
        self.assertFalse(Path(self.target).exists())

    def test_write_failure_is_reported_instead_of_hidden(self):
        bad_target = str(Path(self.folder.name) / "missing-folder" / "log.txt")
        with mock.patch(f"{LOG_UTILS}.filedialog.asksaveasfilename", return_value=bad_target), \
                mock.patch(f"{LOG_UTILS}.messagebox.showerror") as error:
            self.assertFalse(save_log_text(["one"], parent=None))
        error.assert_called_once()


if __name__ == "__main__":
    unittest.main()
