"""Check that the files the app needs at run time are present and unchanged.

build_exe.bat writes a manifest of their SHA-256 digests and bundles it with them.
The manifest catches a missing, stale or damaged helper; it is not authenticity
protection, since anyone able to replace the exe could replace the manifest too.
"""

import hashlib
import json
import sys
from pathlib import Path

REQUIRED_FILES = (
    "switch2_adapter.ps1",
    "switch2_firewall.ps1",
    "switch2_lan.ps1",
    "README.txt",
    "app_icon.ico",
)
MANIFEST_NAME = "resources.json"


def resource_folder() -> Path:
    """Where the bundled files live: next to the modules, or PyInstaller's extract folder."""
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build_manifest(folder: Path) -> dict:
    """Digests of every required file in `folder`; raises FileNotFoundError if one is missing."""
    missing = [name for name in REQUIRED_FILES if not (folder / name).is_file()]
    if missing:
        raise FileNotFoundError(f"Missing required file(s): {', '.join(missing)}")
    return {"version": 1, "files": {name: _digest(folder / name) for name in REQUIRED_FILES}}


def write_manifest(folder: Path, output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(build_manifest(folder), indent=2), encoding="utf-8")


def verify(folder: Path | None = None, *, require_manifest: bool | None = None) -> list[str]:
    """Problems with the run-time files, or an empty list when they are all in order.

    A packaged build must carry its manifest; a copy run from source has none and is
    only checked for missing files.
    """
    folder = folder or resource_folder()
    if require_manifest is None:
        require_manifest = bool(getattr(sys, "frozen", False))
    problems = [f"{name} is missing." for name in REQUIRED_FILES if not (folder / name).is_file()]
    manifest_path = folder / MANIFEST_NAME
    if not manifest_path.is_file():
        if require_manifest:
            problems.append(f"{MANIFEST_NAME} is missing from the build.")
        return problems
    try:
        expected = json.loads(manifest_path.read_text(encoding="utf-8"))["files"]
        if not isinstance(expected, dict):
            raise TypeError
    except (OSError, ValueError, KeyError, TypeError):
        return problems + [f"{MANIFEST_NAME} is unreadable."]
    for name in REQUIRED_FILES:
        path = folder / name
        if path.is_file() and expected.get(name) != _digest(path):
            problems.append(f"{name} does not match the build manifest.")
    return problems


if __name__ == "__main__":
    # build_exe.bat: python switch2_resources.py <output manifest>
    write_manifest(Path(__file__).resolve().parent, Path(sys.argv[1]))
