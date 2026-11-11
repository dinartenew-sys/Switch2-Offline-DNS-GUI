"""Helpers shared by the test modules: a DNS query packet and a free loopback port."""
import socket
import struct


def query(name, qtype=1, txid=b"\x12\x34"):
    """A single-question DNS request for `name`, with the given record type."""
    question = b"".join(bytes([len(p)]) + p for p in name.encode("ascii").split(b"."))
    return txid + struct.pack("!HHHHH", 0x0100, 1, 0, 0, 0) + question + b"\x00" + struct.pack("!HH", qtype, 1)


def free_port(kind):
    """A port on 127.0.0.1 that is free right now, for the given socket kind."""
    with socket.socket(socket.AF_INET, kind) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def run_ps_functions(script, names, body):
    """Run `body` after defining only the named functions taken from `script` (a .ps1 path).

    The functions come from the helper's own source through the PowerShell parser, so a
    test exercises the real code, while `body` replaces every Windows call they make with
    a fake. The helper itself never runs, so nothing on the PC changes.
    """
    import os
    import subprocess
    from pathlib import Path

    powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    wanted = ",".join(f"'{name}'" for name in names)
    command = (
        "$ErrorActionPreference = 'Stop'\n"
        f"$ast = [Management.Automation.Language.Parser]::ParseFile('{script}', [ref]$null, [ref]$null)\n"
        "$found = $ast.FindAll({ param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] "
        f"-and $node.Name -in @({wanted}) }}, $true)\n"
        f"if (@($found).Count -ne @({wanted}).Count) {{ throw 'Function not found in the helper.' }}\n"
        "foreach ($function in $found) { . ([scriptblock]::Create($function.Extent.Text)) }\n"
        + body
    )
    result = subprocess.run(
        [str(powershell), "-NoProfile", "-NonInteractive", "-Command", command],
        capture_output=True, text=True, timeout=60,
    )
    if result.returncode:
        raise AssertionError(result.stderr or result.stdout)
    return result.stdout.strip()
