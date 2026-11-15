SWITCH 2 OFFLINE TOOLKIT V5.1 - INTEGRATED PAYLOAD INJECTOR
========================================================

This is a separate, offline source-code copy based on the user's v4.0 DNS GUI.
It includes an in-window CivSwitch JavaScript payload sender. The original DNS,
HTTP, firewall, LAN, diagnostics, and test functions are retained. Everything
here runs on the PC: none of it needs filesystem access on the console.

What's new in v5.1
------------------
- Faster pre-flight checks. The firewall, route and isolation readings no
  longer start PowerShell: the firewall rules are read from the Windows
  registry store, routes and addresses through the iphlpapi API, and
  isolation from the CIM classes. The setup check that took about 1.2 s now
  takes about 0.5 s, and Check loader and Send react in about 0.5 s
  instead of about 1.7 s. Each check reads exactly what it read before.
- Smaller, faster-starting .exe. The build leaves out TLS and the
  compressors the app never uses, so the single file is about 9.6 MB
  instead of 12.7 MB and its window appears sooner.
- A cleaner, steadier window. The panels are outlined cards, the title bar
  is dark on Windows 10 and 11, the buttons share one outlined style with
  the focused one ringed in the accent colour, and the pre-flight facts are
  a key/value list. The light theme is styled to match. The window and each
  dialog now appear complete and centred instead of flashing a light title
  bar first.
- The Send JS and Browse JS buttons are now just Send and Browse, since
  they handle .py payloads as well as .js ones.

What changed in v5.0
--------------------
- The app is now called the Switch 2 Offline Toolkit, and the single-file
  build is named Switch2_Offline_Toolkit_v<version>.exe.

What changed in v4.1
--------------------
- Restore is safer. An automatic recovery now runs only for the one conflict
  it can safely fix (automatic IPv4 back on, but the toolkit's own profile
  address left behind) and removes only that address. Any other restore
  failure is reported as it is, with Windows' detail, and the backup stays.
- After a confirmed Restore the app renews the adapter's DHCP lease, clears
  the Windows DNS cache (a PC-wide, best-effort step reported separately),
  and shows the DNS servers Windows lists for the adapter. If one website
  still will not load while others do, restart the browser: the app never
  resets browsers or the whole Windows network stack.
- Strict offline mode (Advanced settings). See "Strict offline mode" below.
- Check loader and Send JS now also confirm the actual Windows route to the
  console and pin the connection to the offline adapter.
- Send JS shows the SHA-256 of the exact bytes it will send, reports each
  stage (checking, connecting, sending, waiting) and has a Cancel button.
- Payload library, attempt history, size-limited logs with a redacting
  export preview, a guided "Next" line, and a demo mode. See below.
- The firewall rules now open the listener ports set in Advanced settings.

HOW TO USE THE PAYLOAD INJECTOR
-------------------------------
1. Extract ALL files, then run Open_Switch2_GUI.bat on Windows with Python 3
   and Tkinter installed. The app requests administrator privileges to manage
   networking; the injector by itself does not require elevated permissions.
2. Apply the correct OFFLINE LAN settings, review Pre-flight Check, and ensure
   Windows forwarding, Internet Connection Sharing and bridging are disabled.
   With dual-network mode, keep internet on the OTHER adapter, never on the
   Switch-facing adapter. The switch-facing adapter must have no gateway.
   The "Next" line at the bottom of the window names the next step.
3. Start the DNS/HTTP server if needed for your CivSwitch workflow. Launch
   CivSwitch on the console until it says it is awaiting a payload.
4. In the CivSwitch injector row, choose Switch IP and port
   (defaults 192.168.77.2:9026), then Browse... (or Library...) and select a
   trusted .js or .py file. The line under the row says why an action is
   unavailable, or what Send will check first.
5. Optional: Check loader. This only checks that the TCP port accepts a
   connection: it DOES NOT authenticate the program on the other end. NO
   LOADER YET means nothing is listening yet; open the loader and try again.
   The console may log 'No valid data received' from this empty connection.
6. Select Send. The confirmation shows the size and SHA-256 of the exact
   bytes that will be sent. A FRESH read-only Ethernet, default-route,
   isolation and route-to-the-console check must pass BEFORE anything is
   sent. Results appear in the Activity log and in History.
7. Restore the original network settings with CIVSWITCH LAN settings when
   finished. The injector does not change adapter/firewall settings.

What a send result means
------------------------
- NOT SENT: nothing was written to the console (a check refused, the
  connection failed, or you cancelled before connecting).
- SEND INTERRUPTED: sending had started, so some or all of the payload may
  have been delivered. It is NEVER sent again automatically; check the
  console before deciding to send it again yourself.
- SENT · NO REPLY: the payload was sent; no reply came back (or you stopped
  waiting). This does not show that it failed to run.
- SENT · REPLY: the loader replied; its lines appear in the Activity log.
None of these confirms that the console executed the JavaScript. Cancel
stops the operation; it cannot recall bytes already delivered.

Payload library, digests and history
------------------------------------
- Library... keeps a list of .js and .py files you trust with their name,
  version, source link, author, notes, favourites and the loader/firmware
  versions they declare. Those requirements are declarations: the app does
  not check them on the console. The library is plain data in
  %LOCALAPPDATA%\Switch2OfflineDnsGui\payload_library.json; nothing in it is
  executed, and using an entry only selects the file.
- "Fill digest from file" stores the SHA-256 of the bytes that Send would
  transmit. When an entry has a trusted digest, Send refuses different bytes
  before asking. A digest identifies bytes; it does not make them safe.
- History... lists every LAN change, full sequence, loader check and send,
  with the PC adapter it used, the checks it relied on (and when they were
  read), its stages, the first failure kept apart from later errors, and the
  outcome. Filter by date, action and result, page through 100 at a time,
  and export one attempt. History is a record only: nothing in it resumes an
  operation or sends anything again.
- Advanced settings, "Your console": type your firmware (e.g. 20.4.0) and
  loader. The app cannot read these from the console, so they are always
  shown as declared by you. Send shows them, and notes when a library
  payload declares a different firmware; neither side is verified.

Strict offline mode
-------------------
Turn it on in Advanced settings (it is saved, and off until you turn it on).
With it on, Start server first takes a fresh reading of Ethernet, Default
routes and Isolation (forwarding, Internet Connection Sharing and network
bridging) and refuses unless all three pass; unknown or unreadable counts as
not passing. While the server runs, a watchdog repeats those checks every 30
seconds in either network mode and stops the server if any of them stops
passing. Unplugging or reconnecting the Ethernet cable triggers the same
check at once. Check loader and Send need the same passes in every mode.

What the checks can and cannot prove
------------------------------------
- Refusing DNS names (the log's "none answered by this responder") is not
  isolation. A console with a cached address, its own DNS server, or another
  path to the internet would never ask this PC. The labels next to the names
  describe them; they do not block anything extra.
- Stopping the server is not an internet kill switch.
- Windows can only report its own settings. It cannot see a router's
  internet (WAN) cable, so a router on the Switch's network with its WAN
  connected can still offer the console an IPv6 path the PC never sees.
- The intended offline setup is a direct cable, or a dedicated access point
  with its WAN unplugged. Nothing here guarantees that every Nintendo
  service is blocked, or protects a console or account from a ban.
- LAB_VALIDATION.txt describes how to test a setup for cached/direct-IP
  traffic, alternative DNS and IPv6 paths before relying on it.

Demo mode
---------
Run "Open_Switch2_GUI.bat --demo" (or the exe with --demo) to try the whole
window without administrator rights, a console, or any change to the PC.
Adapters, checks, LAN and firewall results are simulated and say
"(simulated)"; the DNS/HTTP listeners use 127.0.0.1 on free high ports, and
Send goes to a local test loader that only counts and hashes what it
receives. Demo history is kept separately from real history.

SAFETY AND LIMITATIONS
----------------------
- Payloads are NEVER sent automatically, and never resent. Sending JavaScript
  executes it in the console-side loader; only select code you trust.
- Windows checks are a useful safeguard, NOT proof of zero internet exposure.
  For strict isolation, physically unplug the internet/WAN path.
- Local network checks can report UNKNOWN if Windows restricts inspection.
  The injector will not send while a required check is UNKNOWN/WARN/FAIL.
- Default local IP/port are 192.168.77.2:9026. The console must be on the same
  subnet as the offline PC interface (192.168.77.1/24 by default).
- A TCP-open result alone is NOT authentication of CivSwitch.
- Reply is read up to 128 KiB, 120 log lines are shown; click Export to save
  the Activity log. A response timeout after sending does not prove failure.
- To build a single-file .exe, run build_exe.bat on your own Windows machine
  (see "Single-file .exe" near the end of this file).

ORIGINAL v4.0 README (retained below)
====================================

SWITCH 2 OFFLINE DNS GUI V4.0 FOR WINDOWS
========================================

Extract the entire folder and double-click Open_Switch2_GUI.bat.
Windows asks for administrator rights once, when the app starts; the
LAN, firewall and adapter changes it makes later need no further prompt.
The app uses the Windows Python 3 installation with Tkinter, or a
portable copy of Python if you have set one up - see "Running without
installing Python" near the end of this file.

What's new in v4.0
-------------------
- Version number updated to v4.0.
- The Console activity panel is gone. "Wired test confirmed" and the other
  DNS queries the Switch 2 asked for now appear in the Activity log, with a
  per-name count added when you click Stop server. See "Other DNS queries
  seen" below.
- Can be built as a single .exe that needs no Python (build_exe.bat).
  Every build shows its git commit and build date in the window title.
- Restore previous settings also renews the Ethernet IPv4 address, so the
  adapter returns to your router's network without a separate Renew step.
- Advanced settings no longer has Logging or UI/Display options.
- The Dark mode switch in Advanced settings takes effect the next time the
  app starts.

What's new in v3.9
-------------------
- Other DNS queries seen: the Console activity panel now groups every
  DNS name the Switch 2 asked for that was not answered - one line per
  hostname and query type, with a running count and the time it was last
  seen - instead of a growing wall of repeated lines in the Activity log.
  See "Other DNS queries seen" below.
- Wired test summary: a single line in Console activity now states when
  the Switch's own DNS request arrived and when the HTTP reply was sent,
  and turns green once both have happened, so you have one place to
  compare against what the Switch 2 itself reports. See "Run the test".
- Controls row regrouped (Start/Stop/self-test, then LAN/sequence/
  advanced settings) and the window made a little taller so the new
  Console activity sections have room without crowding anything else.

What's new in v3.8
-------------------
- Run full sequence: one button that adds the firewall rules, starts the
  server, and runs the PC self-test in order. See "Run the test" below.
- Other network adapters: the Default routes check can now list Wi-Fi,
  VPN, or other adapters that still have their own default route, with a
  Disable button for each, and a matching Enable button for anything this
  tool has disabled during the current run. See "Other network adapters".
- Advanced settings: optionally also recognize the original Nintendo
  Switch's connection-test hostname, and a listen-only check on a couple
  of extra ports (NTP 123, HTTPS 443) that only confirms nothing besides
  the DNS/HTTP connection test reaches this PC - neither ever changes
  Windows Firewall. See "Advanced settings".
- Custom LAN profile (Advanced settings): the PC IP, the Switch IP and the
  subnet prefix default to 192.168.77.1 / 192.168.77.2 / 24 but can be
  changed, for example to 10.0.0.1 / 10.0.0.2. Both addresses must be
  private and in the same subnet (prefix /16 to /30). To change them:
    1. Restore the adapter's previous settings and remove the firewall
       rules. The app refuses a new profile until both are done, because
       it recognises the address it applied by the profile in use.
    2. Save the new profile in Advanced settings and restart the app.
    3. Apply the LAN profile and add the firewall rules again.
    4. On the console, use the Switch IP, the matching subnet mask, and
       the PC IP as both the gateway and the primary DNS.
  The app sets only the PC adapter; the console's address is up to you.
- A session log file, a Copy log button, and a clear "All clear" message
  once the server is stopped, the firewall rules are removed, and the
  Ethernet profile is restored. See "Activity log and session file".
- Copy diagnostics: one button in the Activity log's header that copies
  the current IP and gateway, the firewall and Setup check status, the
  last Apply/Restore result, and recent activity in one report - useful
  when a Restore is stuck or the router gateway never shows up. See
  "Copy diagnostics" below.

Before starting
---------------
Connect the PC to the Switch 2 over Ethernet, either through the dock or
through a router whose Wi-Fi the Switch 2 joins. Disconnect
Wi-Fi, VPN, and other internet routes. Keep Windows Internet Connection
Sharing and network bridging off.

The Setup check reads your Ethernet address and link, default routes,
and this app's firewall rules. Click Refresh after changing settings.
Current IP shows the wired adapter's current Windows IPv4 address.
Test PC shows the address used for the Switch 2 connection test.
If Windows restricts a check, the app reports its status as Unknown.
Use the direct cable and confirm sharing and bridging are off before
starting.

The app also watches the Ethernet cable. When it is plugged in or pulled
out, the Activity log says so and the Setup check refreshes by itself a
moment later, so Ethernet and Current IP stay current without clicking
Refresh. Once the Ethernet check shows OK, the app pings the Switch 2
address every few seconds and logs "Switch 2 reachable at 192.168.77.2."
the first time the console answers, then "Switch 2 no longer answers at
192.168.77.2." if it stops answering while the cable is still in. A
console that does not reply to pings simply produces no line.

Other network adapters
-----------------------
If Default routes shows a warning, click Manage next to that row. The
dialog lists adapters other than the one connected to the Switch 2 dock
that currently have their own default route - usually Wi-Fi or a VPN -
each with a Disable button. This never touches the Switch 2 adapter; the
helper also refuses to act on whichever adapter currently holds
192.168.77.1, even if the list were somehow out of date.

Anything this tool disables during the current run appears in a second
list in the same dialog with an Enable button, so a mistaken click is
never a dead end. Once re-enabled it drops out of that list, the same as
any adapter normally does once it is Up. If the app is closed and reopened,
use Windows Settings > Network & internet, or ncpa.cpl, to re-enable an
adapter from an earlier run.

Apply the Windows Ethernet settings
-----------------------------------
If an earlier version left Apply disabled and shows a saved backup,
click Restore previous settings first. After the restore completes,
you can apply the profile in the same window. On a direct cable a
DHCP adapter can display a 169.254.x.x address until you apply the profile.

1. With the server stopped, click CIVSWITCH LAN settings in the GUI.
2. Choose the PC Ethernet adapter connected to the dock or router.
3. Click Apply CIVSWITCH LAN settings.
   The app saves the selected adapter's previous IPv4 settings first.
4. Close the LAN settings window and check Ethernet and Default routes
   in the refreshed Setup check.

If the profile is saved and Windows is still activating the address,
leave the dock connected and awake, then click Refresh in Setup check.
Start server also checks that Windows reports the address as usable.
The previous settings stay available in the LAN settings window while
activation is pending.

The profile sets the following on the selected Windows adapter.

  IPv4         192.168.77.1
  Subnet mask  255.255.255.0
  Gateway      blank
  IPv4 DNS     blank

Applying can disconnect that adapter from its current network. Keep
the direct cable, Wi-Fi, VPN and sharing arrangements described above.
The console's wired settings are entered on the Switch 2.
The app supports DHCP and simple static IPv4 configurations. If it cannot
verify a restorable configuration, it reports the issue before applying.
If Windows reports an error or pending status, the dialog shows the first
diagnostic line. Copy error or Copy status copies the full message.

Switch 2 wired settings
-----------------------
  IPv4         192.168.77.2
  Subnet mask  255.255.255.0
  Gateway      192.168.77.1
  Primary DNS  192.168.77.1

Run the test
------------
Once Ethernet shows OK in the Setup check, Run full sequence does steps
1 and 2 below for you, in order, and stops on the first one that does not
succeed. It never touches CIVSWITCH LAN settings - that stays a manual,
per-adapter choice. The button is disabled until the Ethernet check
passes, and Start server, Run PC self-test, CIVSWITCH LAN settings, and
the firewall buttons are locked while it runs; Stop server still works if
you need to abort partway through.

1. Click Add firewall rules.
   The two rules allow traffic from 192.168.77.2 to 192.168.77.1 on
   UDP port 53 and TCP port 80.
2. Click Start server, then Run PC self-test. The test verifies the
   Nintendo DNS answer, an unrelated domain being blocked, and the
   local HTTP response including its Nintendo header.
3. On the Switch 2, run the local connection test (over a cable or the
   local Wi-Fi). Once the app has seen a Nintendo DNS request and sent the
   HTTP reply to 192.168.77.2, the Activity log shows "Connection test
   confirmed" with both times, so you can
   compare that against whatever the Switch 2 itself reports. This is
   separate from the PC self-test.
4. When finished, click Stop server. The firewall buttons manage rules
   created by this GUI. If you used the original batch files, use their
   cleanup batch for those rules.
5. Open CIVSWITCH LAN settings, choose the same adapter, and click
   Restore previous settings, then reconnect your usual network. A
   successful Restore also removes this GUI's firewall rules; if that
   removal fails, the Firewall panel says so and Remove firewall rules
   still works by hand. The
   saved settings are available after reopening the app. If a restored
   static address is still pending, reconnect the original link and
   retry Restore to confirm it and clear the backup.

If Restore fails, the message says why and the backup stays, so Restore
can be tried again. The app recovers by itself from one case only: when
Windows has automatic IPv4 back on but still holds the toolkit's own
profile address, it removes that one address and retries once. It never
removes any other address or forces a static adapter to DHCP.

After a confirmed Restore the app renews a DHCP adapter's lease. If that
leaves the adapter without a router address, it releases and renews that
one adapter once - never every adapter, so the internet adapter in
dual-network mode is untouched. It then clears the Windows DNS cache (that
cache is PC-wide; a failure to clear it is reported on its own and does not
undo the restore). The log records the settings before and after.

The status line names the state, read from Windows settings only (never a
lookup or web test, and a Windows "internet" icon is not taken as proof):
  Configuration restored · waiting for the router's IPv4 lease
  Configuration restored · router ready · DNS listed
  Configuration restored · router ready · DNS unavailable or unverified
  Recovery failed · the backup is kept for another attempt
Copy diagnostics includes the latest one. If one website still will not
load while others do, restart the browser; the app does not touch browsers.

After a successful Restore, the app shows Waiting for router IPv4 while
Windows obtains an address and gateway. You can close the LAN settings
window and watch the status at the bottom of the main window.
Once the cable is back in your router, click Renew Ethernet IPv4 if
Windows is still waiting. It requests a lease for the restored Ethernet
adapter when it is connected and set to automatic IPv4. The button
disappears when Windows reports the router IPv4 address and gateway.
The app checks for about three minutes. Click Refresh to check again later.

When the backup used DHCP with no manually configured DNS servers,
Restore also tells Windows to use the router's IPv4 DNS. After you
reconnect the router, allow Windows to obtain its lease. If you already
restored with v3.3 and your Ethernet adapter uses automatic DNS, you can
reset its IPv4 DNS in an administrator Command Prompt:

  netsh interface ipv4 set dnsservers name="Ethernet" source=dhcp

Use the adapter's actual name if it differs.

Stop server closes the listeners during a PC self-test or while a
firewall action is pending. Firewall rules persist until removed using
the button.

Other DNS queries seen
-----------------------
While the server is running, any DNS name the Switch 2 asks for that
this app does not answer - telemetry, update checks, anything other
than the connection-test hostname - appears in the Activity log as
"-> BLOCKED" the first time it is seen. Repeats of the same name are not
logged again, so a name the console retries constantly cannot flood the
log. When you click Stop server, the Activity log adds one summary line
per name and query type (A, AAAA, and so on) with how many times it was
asked and when it was last seen. The counts restart each time you click
Start server.

Dual-network mode (offline Wi-Fi for the Switch 2)
---------------------------------------------------
The PC can keep its own internet on one adapter while the Switch 2 uses
a separate, offline network on another. The PC's Wi-Fi card cannot host
such a network itself, so the offline side is a small access point box
running in access-point (bridge) mode with no internet cable, plugged
into a second wired adapter on the PC (for example a USB Ethernet
adapter). The Switch 2 joins that access point's Wi-Fi.

Why not the PC's own Wi-Fi card? A Wi-Fi card in a PC normally joins a
network that something else broadcasts. To host a network itself, its
driver must support access-point ("hosted network") mode, and many
current cards, including the Intel Wi-Fi 7 BE200, report that they do
not. Windows Mobile Hotspot does broadcast on such cards, but it is built
on Internet Connection Sharing: whatever joins it gets the PC's internet,
and that sharing is controlled by Windows, not by this app. That is the
opposite of an offline network, so this app does not use it.

Ways to get the Switch 2 onto an offline network:

  Direct cable (the normal mode)   No extra hardware. The Switch 2 is
                                   wired to the PC through the dock, and
                                   the PC has no internet while the
                                   profile is applied.
  Access point box (recommended)   A small Wi-Fi access point set to
                                   access-point or bridge mode (routing,
                                   NAT and DHCP off) with no internet
                                   cable, plugged into a second wired
                                   adapter on the PC such as a USB
                                   Ethernet adapter. The PC keeps its
                                   internet, and the isolation comes from
                                   the wiring, not from Windows settings.
  USB Wi-Fi dongle with AP mode    Cheaper, but it depends on the dongle's
                                   own driver and software, and Windows 11
                                   has dropped most hosted-network support.
                                   Check that a specific model still works
                                   on Windows 11 before buying.
  Windows Mobile Hotspot           Not supported by this app, for the
                                   reason above.

Turn the mode on in Advanced settings. While it is on:

- The Setup check expects the internet route to stay on another adapter
  and fails if the offline adapter ever gets a gateway.
- A new Isolation row confirms that IP forwarding and Internet Connection
  Sharing are off, so nothing links the two networks. The running server
  re-checks this every 30 seconds and stops itself if that changes.
- Add firewall rules ties the rules to the offline adapter only, so the
  listeners are never reachable through the internet-connected adapter.
  Apply the CIVSWITCH LAN profile to the offline adapter first.
- Manage (other adapters) is locked, so the internet adapter cannot be
  disabled by mistake.

In dual-network mode, Apply also refuses an adapter that has a default
gateway, because there that is the adapter carrying the PC's internet
connection. Choose the adapter connected to the offline access point
instead. The normal direct-cable setup has no such refusal: applying the
profile to the adapter on the dock's router is expected, and Restore
previous settings puts its gateway back.

Advanced settings
-----------------
Click Advanced settings… in the controls row for two local-only options
that take effect the next time the server starts:

- Also recognize the original Nintendo Switch's connection-test hostname
  (ctest.cdn.nintendo.net) alongside the Switch 2's. This is on by default.
- Watch extra ports (NTP 123, HTTPS 443) that never answer anything -
  they only log that something reached them, so you can see for yourself
  that nothing besides the DNS/HTTP connection test leaves this PC. A
  port already used by a Windows service is skipped and logged; it never
  stops the real DNS/HTTP listeners from starting.

The DNS and HTTP listener ports can also be changed here while the server
is stopped and no GUI firewall rules are installed. Add firewall rules
opens the ports in use. The Switch 2 itself always uses DNS 53 and HTTP 80,
so other ports are only for testing on this PC.

The network mode (dual-network) and Strict offline mode can only change
while the server is stopped; the network mode also waits until the GUI
firewall rules are removed, so their scope always matches the mode.

Activity log and session file
------------------------------
Copy log copies everything currently shown in the Activity log to the
clipboard. Every session also writes its own timestamped log file under:

  %LOCALAPPDATA%\Switch2OfflineDnsGui\logs

The app keeps the most recent 20 sessions, splits a session into numbered
parts past 2 MiB, and keeps the folder under 20 MiB by deleting the oldest
files first. A line near the top of the Activity log on each launch shows
that session's file path. The Activity log panel keeps its newest 600
lines and says how many earlier lines it dropped.

Export opens a preview of exactly what will be saved or copied (the newest
5,000 lines). Redaction is on by default: it hides profile folder names
(C:\Users\<user>), e-mail addresses, credential-like text and loader
replies. It is best effort, so read the preview before sharing. Copy
diagnostics applies the same redaction.

Once the server is stopped, no GUI firewall rule is installed, and Windows
confirms that the Ethernet profile is no longer applied and no backup is
waiting, the app shows "All clear" above the Next line at the bottom of
the window. If Windows cannot be read, it says it could not verify the
Ethernet settings instead of reassuring you.

Copy diagnostics
----------------
Click Copy diagnostics, next to Export in the Activity log's header, to
copy a single troubleshooting report to the clipboard: the current IP
and gateway, the adapter's name and link state, the Firewall check and
Setup check results, the result of the last Apply or Restore (including
its full detail text, the same text Copy error / Copy status would give
you), and the most recent lines from the Activity log.

It reads only what the app already knows at that moment - clicking it
does not re-check anything on Windows, so it is instant and reflects
whatever is currently shown elsewhere in the window. This is the
fastest way to capture the state of a stuck Restore or a missing router
gateway, whether for your own notes or to paste when asking for help.

Running without installing Python
----------------------------------
Open_Switch2_GUI.bat normally looks for a system install of Python 3
with Tkinter. If you would rather carry a self-contained copy with the
app, create a folder named python-embed next to Open_Switch2_GUI.bat and
put a Python runtime in it that includes Tkinter (the official embeddable
package does not include Tkinter by itself - you would copy in its Tcl/Tk
files, or use a distribution that already bundles them) so that
python-embed\pythonw.exe exists. The launcher uses it automatically
whenever it is present, before it looks for a system install at all.

Single-file .exe (no Python needed)
------------------------------------
build_exe.bat first checks the code - ruff for the Python files,
PSScriptAnalyzer for the PowerShell helpers, then the tests below - and
only then builds dist\Switch2_Offline_Toolkit_v5.1.exe with PyInstaller. It
bundles a SHA-256 manifest of the helpers, README and icon (the app warns
at start-up if one is missing or changed), then runs the new exe with
--smoke-test to check that it starts, finds its files and closes, without
elevation or any network change. Close the app before building. Install
the tested tool versions once with:

  python -m pip install -r requirements-build.txt
  Install-Module PSScriptAnalyzer -RequiredVersion 1.25.0 -Scope CurrentUser   (in PowerShell)

Copy that one file to any Windows PC and double-click it - the PowerShell
helpers are bundled inside.

Faster start-up: "build_exe.bat onedir" runs the same checks but builds a
folder, dist\Switch2_Offline_Toolkit_v5.1\, holding the exe and its files
already unpacked. A single-file exe unpacks itself to a temporary folder
on every launch; the folder build skips that. On the PC it was measured on,
the demo window appeared in about 0.18 s instead of 0.7 s. Copy the whole
folder, not just the exe inside it.

Every build names itself. The window title ends with "build 3178db8
(2026-11-10)" - the git commit it was built from and the build date - and
the Activity log, each session log file and the Copy diagnostics report
carry the same "Build ..." line, so you can always tell which build you
are running. A + after the commit means uncommitted changes went into the
build. A copy run from the source folder with Open_Switch2_GUI.bat shows
"build dev" instead.

You do not have to build it yourself. GitHub builds the .exe for every
pull request and every push to main: open the run under the repository's
Actions tab and download it from the Artifacts section at the bottom of
the page. Pushing a tag that starts with v (for example v5.1) also
attaches the .exe to a GitHub Release.

Developer tests
---------------
From this folder run:

  python -m unittest discover -s tests

The tests start the DNS/HTTP responder on 127.0.0.1 with free high ports,
so they need no Switch 2, no administrator rights, and change nothing on
Windows. The dialogs live in switch2_dialogs.py; the main window stays in
Switch2_Offline_DNS_GUI.pyw.

This experimental responder answers locally and never forwards DNS.
The GUI accepts requests from the Switch IP and the PC's local address.
The PC self-test checks the listeners on Windows. The console's wired
connection test determines whether the Switch 2 accepts the setup.
