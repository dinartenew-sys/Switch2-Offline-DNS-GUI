"""Shared launcher for the elevated PowerShell helpers (adapter, firewall, LAN)."""

import os
import subprocess
from pathlib import Path


def powershell_exe() -> Path:
    """Windows PowerShell 5.1 by full path, so a planted powershell.exe on PATH is never used."""
    return (
        Path(os.environ.get("SystemRoot", r"C:\Windows"))
        / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    )


def elevation_errors(request: str) -> dict[int, str]:
    """Exit codes 10-12, which every helper uses for the administrator prompt.

    `request` is written as it reads mid-sentence, e.g. "firewall request" or "LAN request".
    """
    return {
        10: f"{request[:1].upper()}{request[1:]} cancelled at the Windows administrator prompt.",
        11: f"Windows could not open the administrator prompt for the {request}.",
        12: f"Windows did not grant administrator rights for the {request}.",
    }


def run_helper(module_file: str, *arguments: str, encoding: str | None = "utf-8") -> subprocess.CompletedProcess:
    """Run the .ps1 next to `module_file` with `arguments`. Raises OSError if it cannot start.

    encoding=None decodes output with the Windows code page instead of UTF-8.
    """
    helper = Path(module_file).with_suffix(".ps1")
    return subprocess.run(
        [str(powershell_exe()), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
         "-File", str(helper), *arguments],
        creationflags=subprocess.CREATE_NO_WINDOW,
        capture_output=True,
        text=True,
        encoding=encoding,
        errors="replace",
    )
