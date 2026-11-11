"""Per-attempt history: what each LAN change, full sequence, loader check and payload
send did, with the evidence it relied on and how it ended.

Records are appended as JSON lines in the app's data folder. Reading them back is for
review only: a stored record never resumes an operation or authorises another send.
"""

import json
import threading
import uuid
from datetime import datetime
from pathlib import Path
from time import monotonic

from switch2_config import app_data_dir

HISTORY_FILE_NAME = "history.jsonl"
DEMO_HISTORY_FILE_NAME = "history-demo.jsonl"
# When the file passes this size it is cut back to its newest KEEP_RECORDS lines.
MAX_HISTORY_BYTES = 2 * 1024 * 1024
KEEP_RECORDS = 1000

KINDS = {
    "lan_apply": "Apply LAN profile",
    "lan_restore": "Restore previous settings",
    "full_sequence": "Run full sequence",
    "loader_check": "Check loader",
    "payload_send": "Send JS",
}

_write_lock = threading.Lock()


def now_text():
    return datetime.now().isoformat(timespec="seconds")


class Attempt:
    """One attempt, filled in as it runs; finish() returns the record to store.

    The first failure stays the headline: later errors (cleanup, retry, rollback)
    are kept separately so they never replace what went wrong first.
    """

    def __init__(self, kind, *, build, demo=False, **context):
        self.kind = kind
        self.record = {
            "id": uuid.uuid4().hex[:10],
            "kind": kind,
            "action": KINDS.get(kind, kind),
            "build": build,
            "demo": demo,
            "started": now_text(),
            "context": {key: value for key, value in context.items() if value is not None},
            "checks": [],
            "stages": [],
            "first_failure": None,
            "later_errors": [],
        }
        self._started = monotonic()
        self._lock = threading.Lock()

    @property
    def id(self):
        return self.record["id"]

    def add_context(self, **context):
        with self._lock:
            self.record["context"].update({key: value for key, value in context.items() if value is not None})

    def stage(self, name, detail=""):
        with self._lock:
            self.record["stages"].append({"at": now_text(), "stage": name, "detail": str(detail)})

    def checks(self, rows):
        """The read-only checks this attempt relied on, with when they were read."""
        read_at = now_text()
        with self._lock:
            self.record["checks"].extend(
                {"name": name, "state": state, "detail": detail, "read_at": read_at}
                for name, state, detail in rows or ()
            )

    def fail(self, message):
        with self._lock:
            if self.record["first_failure"] is None:
                self.record["first_failure"] = str(message)
            else:
                self.record["later_errors"].append(str(message))

    def finish(self, outcome, detail=""):
        with self._lock:
            self.record["finished"] = now_text()
            self.record["duration_s"] = round(monotonic() - self._started, 2)
            self.record["outcome"] = outcome
            if detail:
                self.record["outcome_detail"] = str(detail)
            return json.loads(json.dumps(self.record))


def history_file(demo=False) -> Path:
    return app_data_dir() / (DEMO_HISTORY_FILE_NAME if demo else HISTORY_FILE_NAME)


def append_record(record, path: Path | None = None) -> bool:
    """Append one finished record; best effort, never raises."""
    target = path or history_file(record.get("demo", False))
    line = json.dumps(record, ensure_ascii=False) + "\n"
    with _write_lock:
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            with open(target, "a", encoding="utf-8") as file:
                file.write(line)
            if target.stat().st_size > MAX_HISTORY_BYTES:
                lines = target.read_text(encoding="utf-8").splitlines(keepends=True)
                # Write a copy and swap it in, so a crash mid-write cannot empty the history.
                temporary = target.with_suffix(".tmp")
                temporary.write_text("".join(lines[-KEEP_RECORDS:]), encoding="utf-8")
                temporary.replace(target)
            return True
        except OSError:
            return False


def load_records(path: Path | None = None, demo=False):
    """Every readable record, newest first. Unreadable lines are skipped."""
    try:
        text = (path or history_file(demo)).read_text(encoding="utf-8")
    except OSError:
        return []
    records = []
    for line in text.splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict) and isinstance(record.get("id"), str):
            records.append(record)
    return sorted(records, key=lambda record: str(record.get("started", "")), reverse=True)


def filter_records(records, *, date="", kind="", outcome=""):
    """Records matching a date prefix (YYYY-MM-DD or part of it), an action and a result."""
    date = date.strip()
    return [
        record for record in records
        if (not date or str(record.get("started", "")).startswith(date))
        and (not kind or record.get("kind") == kind)
        and (not outcome or record.get("outcome") == outcome)
    ]


def summary(record):
    """One line for the history list."""
    context = record.get("context", {})
    target = context.get("target") or context.get("adapter") or ""
    if context.get("target") and context.get("adapter"):
        target = f"{context['target']} via {context['adapter']}"
    payload = context.get("payload")
    parts = [str(record.get("started", "")).replace("T", " "), record.get("action", record.get("kind", "")),
             str(record.get("outcome", "unfinished")).upper().replace("_", " ")]
    if target:
        parts.append(str(target))
    if payload:
        parts.append(str(payload))
    if record.get("demo"):
        parts.append("DEMO")
    return "   ".join(parts)
