"""PC-side performance measurements for the toolkit. Changes nothing on Windows.

    python tools\\benchmark.py all [--json out.json]
    python tools\\benchmark.py burst|payload|startup|preflight|exe [...]

- burst:     the demo window (hidden, loopback only) under a DNS burst from 127.0.0.1:
             queue peak, main-thread time, how long a log line queued after the burst
             waits, and whether every request was counted.
- payload:   main-thread time from Send JS to the confirmation for a 4 MiB file.
- startup:   building the main window from source until its first idle.
- preflight: the real read-only Windows setup check (no elevation, nothing changed),
             with the number of PowerShell processes it starts.
- exe:       launch-to-exit time of `<exe> --smoke-test` (bundled files + Tk ready),
             for each exe path given with --exe.

The GUI is loaded with elevation patched out and demo mode installed, as the tests
do; app data and preferences go to a temporary folder.
"""

import argparse
import ctypes
import importlib.machinery
import importlib.util
import json
import os
import socket
import statistics
import struct
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest import mock

APP_FOLDER = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP_FOLDER))
SANDBOX = Path(tempfile.mkdtemp(prefix="switch2-bench-"))
os.environ["LOCALAPPDATA"] = str(SANDBOX)


def load_app():
    import switch2_config

    switch2_config.PREFS_FILE = SANDBOX / "prefs.json"
    loader = importlib.machinery.SourceFileLoader("switch2_gui", str(APP_FOLDER / "Switch2_Offline_DNS_GUI.pyw"))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    with mock.patch.object(ctypes.windll.shell32, "IsUserAnAdmin", return_value=1):
        loader.exec_module(module)
    return module


def demo_window(app):
    import tkinter as tk

    import switch2_demo

    root = tk.Tk()
    root.withdraw()
    loader = switch2_demo.install(app.__dict__, "127.0.0.1")
    app.check_ethernet = lambda host, prefix=24: ("pass", "benchmark")
    started = time.perf_counter()
    gui = app.SwitchGui(root, host="127.0.0.1", switch_ip="127.0.0.1", prefix=24,
                        dns_port=app.free_loopback_port(socket.SOCK_DGRAM),
                        http_port=app.free_loopback_port(socket.SOCK_STREAM), demo=True, loader_port=loader.port)
    return root, gui, loader, started


def pump(root, until, timeout=30.0):
    deadline = time.perf_counter() + timeout
    while not until():
        if time.perf_counter() > deadline:
            raise TimeoutError("timed out")
        root.update()
        time.sleep(0.001)


def close(root, gui, loader):
    if gui.responders is not None:
        gui.stop()
        pump(root, lambda: gui.responders is None and not gui.pending)
    loader.close()
    if gui.log_file is not None:
        gui.log_file.close()
    root.destroy()


def dns_query(name, ident):
    header = struct.pack("!HHHHHH", ident & 0xFFFF, 0x0100, 1, 0, 0, 0)
    question = b"".join(bytes([len(part)]) + part.encode() for part in name.split(".")) + b"\0"
    return header + question + struct.pack("!HH", 1, 1)


def bench_startup(app, runs=5):
    times = []
    for _ in range(runs):
        root, gui, loader, started = demo_window(app)
        root.update_idletasks()
        root.update()
        times.append((time.perf_counter() - started) * 1000)
        close(root, gui, loader)
    return {"window_build_ms_median": round(statistics.median(times), 1),
            "window_build_ms_all": [round(t, 1) for t in times]}


def bench_burst(app, requests=20000, clients=8):
    from switch2_offline_dns_http import SWITCH2_HOST

    root, gui, loader, _ = demo_window(app)
    stats = {"ticks": 0, "busy_s": 0.0, "max_tick_ms": 0.0, "peak_queue": 0}
    original = gui.process_events

    def measured():
        stats["peak_queue"] = max(stats["peak_queue"], gui.events.qsize())
        begun = time.perf_counter()
        try:
            return original()
        finally:
            spent = time.perf_counter() - begun
            stats["ticks"] += 1
            stats["busy_s"] += spent
            stats["max_tick_ms"] = max(stats["max_tick_ms"], spent * 1000)

    gui.process_events = measured
    writes = []
    if gui.log_file is not None:
        file_write = gui.log_file.write

        def timed_write(text):
            begun = time.perf_counter()
            file_write(text)
            writes.append(time.perf_counter() - begun)
        gui.log_file.write = timed_write
    marker_seen = {}
    original_write_log = gui.write_log

    def watch_marker(lines):
        if any(line == "BENCH MARKER" for _stamp, line in lines):
            marker_seen["at"] = time.perf_counter()
        return original_write_log(lines)
    gui.write_log = watch_marker

    gui.start()
    pump(root, lambda: gui.status["text"] == "SERVER RUNNING" and not gui.pending)
    blocked_names = [f"blocked{n}.example.invalid" for n in range(20)]
    sent = {"answered": 0, "blocked": 0, "lost": 0}
    lock = threading.Lock()

    def client(number):
        counts = {"answered": 0, "blocked": 0, "lost": 0}
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind(("127.0.0.1", 0))
            sock.settimeout(2)
            for index in range(requests // clients):
                answered = index % 2 == 0
                name = SWITCH2_HOST if answered else blocked_names[index % len(blocked_names)]
                sock.sendto(dns_query(name, number * 100000 + index), ("127.0.0.1", gui.dns_port))
                try:
                    sock.recv(512)
                    counts["answered" if answered else "blocked"] += 1
                except OSError:
                    counts["lost"] += 1
        with lock:
            for key, value in counts.items():
                sent[key] += value

    workers = [threading.Thread(target=client, args=(n,)) for n in range(clients)]
    begun = time.perf_counter()
    for worker in workers:
        worker.start()
    pump(root, lambda: not any(worker.is_alive() for worker in workers), timeout=300)
    burst_s = time.perf_counter() - begun
    queued_at = time.perf_counter()
    gui.log("BENCH MARKER")
    pump(root, lambda: "at" in marker_seen, timeout=300)
    marker_wait_ms = (marker_seen["at"] - queued_at) * 1000
    pump(root, lambda: gui.events.qsize() == 0, timeout=300)
    root.update()
    counted = sum(entry["count"] for entry in gui.blocked_dns.values())
    result = {
        "requests_answered": sent["answered"], "requests_blocked": sent["blocked"], "lost": sent["lost"],
        "burst_s": round(burst_s, 2), "requests_per_s": round((sent["answered"] + sent["blocked"]) / burst_s),
        "peak_queue": stats["peak_queue"],
        "main_thread_busy_ms": round(stats["busy_s"] * 1000), "max_tick_ms": round(stats["max_tick_ms"], 1),
        "ticks": stats["ticks"],
        "log_line_after_burst_waited_ms": round(marker_wait_ms, 1),
        "blocked_counted": counted, "blocked_counts_match": counted == sent["blocked"],
        "log_file_writes": len(writes),
        "log_file_write_ms_median": round(statistics.median(writes) * 1000, 3) if writes else None,
        "log_file_write_ms_max": round(max(writes) * 1000, 3) if writes else None,
    }
    close(root, gui, loader)
    return result


def bench_payload(app, runs=5):
    from tkinter import messagebox

    payload = SANDBOX / "bench-payload.js"
    payload.write_bytes(b"// benchmark\n" + b"var a = 1;\n" * (4 * 1024 * 1024 // 11 - 2))
    root, gui, loader, _ = demo_window(app)
    gui.inject_payload_path.set(str(payload))
    blocked, total = [], []
    asked = {}

    def ask(*_args, **_kwargs):
        asked["at"] = time.perf_counter()
        return False

    with mock.patch.object(messagebox, "askyesno", ask):
        for _ in range(runs):
            asked.clear()
            begun = time.perf_counter()
            gui.send_payload()
            returned = time.perf_counter()
            # The main thread may hand the file to a worker; wait for the confirmation.
            pump(root, lambda: "at" in asked)
            # Up to the confirmation call: a mocked dialog returns at once.
            blocked.append((min(returned, asked["at"]) - begun) * 1000)
            total.append((asked["at"] - begun) * 1000)
    close(root, gui, loader)
    return {"bytes": payload.stat().st_size,
            "main_thread_blocked_ms_median": round(statistics.median(blocked), 1),
            "send_to_confirmation_ms_median": round(statistics.median(total), 1)}


def bench_preflight(runs=5):
    import switch2_preflight

    starts = []
    real_run = subprocess.run

    def counting_run(*args, **kwargs):
        starts.append(1)
        return real_run(*args, **kwargs)

    times = []
    with mock.patch.object(switch2_preflight.subprocess, "run", counting_run):
        for _ in range(runs):
            begun = time.perf_counter()
            switch2_preflight.run_preflight("192.168.77.1", "192.168.77.2")
            times.append(time.perf_counter() - begun)
    return {"preflight_ms_median": round(statistics.median(times) * 1000),
            "preflight_ms_all": [round(t * 1000) for t in times],
            "helper_processes_per_check": len(starts) // runs}


def demo_window_handle():
    """The visible demo main window, if one is open."""
    user32 = ctypes.windll.user32
    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def visit(handle, _):
        if user32.IsWindowVisible(handle):
            buffer = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(handle, buffer, 256)
            if buffer.value.startswith("Switch 2 Offline Toolkit") and "[DEMO" in buffer.value:
                found.append(handle)
        return True

    user32.EnumWindows(visit, None)
    return found[0] if found else None


def app_process_usage(name):
    """CPU seconds and working set of every running process called `name` (the exe's stem).

    A one-file exe runs as two processes (the unpacker and the app); both count.
    """
    output = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         f"Get-Process '{name}' | ForEach-Object {{ '{{0}} {{1}}' -f $_.TotalProcessorTime.TotalSeconds, "
         "$_.WorkingSet64 }"], capture_output=True, text=True, check=True).stdout.split()
    values = [float(value) for value in output]
    return sum(values[0::2]), sum(values[1::2]), len(values) // 2


def idle_usage(name, settle=3.0, window=20.0):
    time.sleep(settle)
    cpu_before, _, _ = app_process_usage(name)
    time.sleep(window)
    cpu_after, memory, processes = app_process_usage(name)
    return {"idle_cpu_percent_of_one_core": round((cpu_after - cpu_before) / window * 100, 2),
            "idle_working_set_mb": round(memory / 2**20, 1), "processes": processes}


def bench_exe(paths, runs=5):
    """Launch-to-exit of --smoke-test, and launch-to-visible demo window (then closed)."""
    results = {}
    if demo_window_handle() is not None:
        raise SystemExit("Close the open demo window first.")
    for path in paths:
        path = str(Path(path).resolve())
        smoke, window = [], []
        for _ in range(runs):
            output = SANDBOX / "smoke.json"
            begun = time.perf_counter()
            subprocess.run([path, "--smoke-test", str(output)], check=True)
            smoke.append((time.perf_counter() - begun) * 1000)
            begun = time.perf_counter()
            process = subprocess.Popen([path, "--demo"])
            while (handle := demo_window_handle()) is None:
                if time.perf_counter() - begun > 60:
                    process.kill()
                    raise TimeoutError("no demo window")
                time.sleep(0.005)
            window.append((time.perf_counter() - begun) * 1000)
            if not smoke[1:]:
                idle = idle_usage(Path(path).stem)
            ctypes.windll.user32.PostMessageW(handle, 0x0010, 0, 0)  # WM_CLOSE
            process.wait(timeout=30)
            time.sleep(0.5)
        results[Path(path).parent.name + "/" + Path(path).name] = {
            "smoke_launch_to_exit_ms_median": round(statistics.median(smoke)),
            "smoke_all_ms": [round(t) for t in smoke],
            "launch_to_visible_demo_window_ms_median": round(statistics.median(window)),
            "window_all_ms": [round(t) for t in window], **idle}
    return results


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("what", choices=("all", "burst", "payload", "startup", "preflight", "exe"))
    parser.add_argument("--exe", action="append", default=[])
    parser.add_argument("--requests", type=int, default=20000)
    parser.add_argument("--json")
    options = parser.parse_args()
    results = {"python": sys.version.split()[0], "cpus": os.cpu_count()}
    app = None
    if options.what in ("all", "startup", "burst", "payload"):
        app = load_app()
    if options.what in ("all", "startup"):
        results["startup"] = bench_startup(app)
    if options.what in ("all", "burst"):
        results["burst"] = bench_burst(app, requests=options.requests)
    if options.what in ("all", "payload"):
        results["payload"] = bench_payload(app)
    if options.what in ("all", "preflight"):
        results["preflight"] = bench_preflight()
    if options.what in ("all", "exe") and options.exe:
        results["exe"] = bench_exe(options.exe)
    text = json.dumps(results, indent=2)
    print(text)
    if options.json:
        Path(options.json).write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
