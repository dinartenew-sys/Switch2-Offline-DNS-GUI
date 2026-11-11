"""The local payload library and the identity (SHA-256) of the bytes that will be sent.

Everything here works on the PC's own files. Library entries are plain data: nothing
in them is ever executed, and remembering a payload never sends it. Compatibility
fields are what the user or the payload's author declared; the app cannot verify
them on the console.
"""

import hashlib
import json
from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path

from switch2_config import app_data_dir

LIBRARY_FILE_NAME = "payload_library.json"
MAX_FIELD_LENGTH = 2000
MAX_ENTRIES = 500
TEXT_FIELDS = ("name", "version", "source_url", "description", "author",
               "requires_loader", "requires_firmware", "notes", "expected_sha256")


@dataclass(frozen=True)
class PayloadEntry:
    path: str
    name: str = ""
    version: str = ""
    source_url: str = ""
    description: str = ""
    author: str = ""
    # Declared requirements, shown as declarations, never as verified facts.
    requires_loader: str = ""
    requires_firmware: str = ""
    notes: str = ""
    favourite: bool = False
    # A digest the user trusts for this file; when set, Send refuses different bytes.
    expected_sha256: str = ""

    @property
    def title(self):
        name = self.name or Path(self.path).name
        return f"{name} {self.version}".strip()


@dataclass(frozen=True)
class PayloadIdentity:
    """What the confirmation shows and the history records about one payload."""
    file_name: str
    file_size: int
    file_sha256: str
    sent_size: int
    sent_sha256: str

    @property
    def normalised(self):
        """True when the bytes sent differ from the file (a UTF-8 BOM was removed)."""
        return self.file_sha256 != self.sent_sha256


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def identify(path, sent_bytes: bytes, raw: bytes | None = None) -> PayloadIdentity:
    """Digests of the original file and of the exact approved bytes that will be sent.

    Pass `raw`, the file bytes the payload was decoded from, so both digests describe
    one read of the file; without it the file is read again.

    A digest identifies bytes. It does not show that the JavaScript is safe, or that
    the console ran it.
    """
    if raw is None:
        raw = Path(path).read_bytes()
    return PayloadIdentity(Path(path).name, len(raw), sha256(raw), len(sent_bytes), sha256(sent_bytes))


def normalise_digest(value: str) -> str:
    """A lowercase 64-hex SHA-256, or "" for an empty value; ValueError otherwise."""
    text = "".join(str(value).split()).lower()
    if not text:
        return ""
    if len(text) != 64 or any(character not in "0123456789abcdef" for character in text):
        raise ValueError("A SHA-256 digest is 64 hexadecimal characters.")
    return text


def library_file() -> Path:
    return app_data_dir() / LIBRARY_FILE_NAME


def _entry_from_data(row) -> PayloadEntry | None:
    """Accept only known fields with plain values; anything else in the file is ignored."""
    if not isinstance(row, dict) or not isinstance(row.get("path"), str) or not row["path"].strip():
        return None
    values = {"path": row["path"][:MAX_FIELD_LENGTH]}
    for name in TEXT_FIELDS:
        value = row.get(name, "")
        values[name] = value[:MAX_FIELD_LENGTH] if isinstance(value, str) else ""
    values["favourite"] = row.get("favourite") is True
    try:
        values["expected_sha256"] = normalise_digest(values["expected_sha256"])
    except ValueError:
        values["expected_sha256"] = ""
    return PayloadEntry(**values)


def load_library(path: Path | None = None) -> tuple[PayloadEntry, ...]:
    """Saved entries, favourites first, then by name; an unreadable file gives none.

    Use read_library() where an unreadable file must not pass for an empty one.
    """
    return read_library(path)[0]


def read_library(path: Path | None = None) -> tuple[tuple[PayloadEntry, ...], str | None]:
    """(entries, problem). A missing file is an empty library with no problem; a file
    that exists but cannot be read or is not a library gives no entries and a problem.
    """
    target = path or library_file()
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return (), None
    except (OSError, ValueError):
        return (), f"The payload library {target} could not be read."
    if not isinstance(data, dict) or not isinstance(data.get("payloads", []), list):
        return (), f"The payload library {target} is not in the expected format."
    rows = data.get("payloads", ())
    entries = [entry for entry in map(_entry_from_data, rows[:MAX_ENTRIES]) if entry is not None]
    return tuple(sorted(entries, key=lambda entry: (not entry.favourite, entry.title.casefold()))), None


_cache = {"key": None, "entries": ()}


def cached_library(path: Path | None = None) -> tuple[PayloadEntry, ...]:
    """load_library(), re-read only when the file's size or modification time changes.

    For display hints only: sending always reads the library afresh.
    """
    target = path or library_file()
    try:
        stat = target.stat()
        key = (str(target), stat.st_mtime_ns, stat.st_size)
    except OSError:
        key = (str(target), None, None)
    if _cache["key"] != key:
        _cache["entries"] = load_library(target)
        _cache["key"] = key
    return _cache["entries"]


def save_library(entries, path: Path | None = None) -> bool:
    target = path or library_file()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = {"version": 1, "payloads": [asdict(entry) for entry in list(entries)[:MAX_ENTRIES]]}
        temporary = target.with_suffix(".tmp")
        temporary.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        temporary.replace(target)
        return True
    except OSError:
        return False


def upsert(entries, entry: PayloadEntry):
    """The entries with `entry` added, or replacing the one for the same file."""
    key = str(Path(entry.path)).casefold()
    kept = [existing for existing in entries if str(Path(existing.path)).casefold() != key]
    return tuple(kept) + (entry,)


def remove(entries, path):
    key = str(Path(path)).casefold()
    return tuple(entry for entry in entries if str(Path(entry.path)).casefold() != key)


def find(entries, path) -> PayloadEntry | None:
    key = str(Path(path)).casefold()
    return next((entry for entry in entries if str(Path(entry.path)).casefold() == key), None)


def edited(entry: PayloadEntry, **changes) -> PayloadEntry:
    """`entry` with validated changes; ValueError names the field that is wrong."""
    known = {field.name for field in fields(PayloadEntry)}
    for name in changes:
        if name not in known:
            raise ValueError(f"Unknown payload field: {name}")
    if "expected_sha256" in changes:
        changes["expected_sha256"] = normalise_digest(changes["expected_sha256"])
    for name, value in changes.items():
        if name != "favourite" and len(str(value)) > MAX_FIELD_LENGTH:
            raise ValueError(f"{name.replace('_', ' ').capitalize()} is too long.")
    return replace(entry, **changes)
