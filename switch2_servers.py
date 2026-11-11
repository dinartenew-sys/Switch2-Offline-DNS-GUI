"""Plain-language labels for Switch 2 server names, for the Activity log.

Source: the Switch 2 section of the community Server List at
https://github.com/kinnay/NintendoClients/wiki/Server-List (checked 2026-11-11).
It is community-maintained, not an official Nintendo list, and it can go out
of date. A name that is not listed gets no label; nothing is guessed.
"""

_EXACT = {
    "api.p01.lp1.ctest.srv.nintendo.net": "Connection test API",
    "ctest-dl.p01.lp1.ctest.srv.nintendo.net": "Connection test: download speed",
    "ctest-ul.p01.lp1.ctest.srv.nintendo.net": "Connection test: upload speed",
    "ctest.p01.ctest.srv.nintendo.net": "Connection test: connectivity check",
    "ctest.cdn.nintendo.net": "Connection test: connectivity check",
    "dauth.p01.lp1.ndas.srv.nintendo.net": "Device authentication",
    "aauth.p01.lp1.ndas.srv.nintendo.net": "Application authentication",
    "e0d67c509fb203858ebcb2fe3f88c2aa.baas.nintendo.com": "User services (Switch users)",
    "cdn-image-e0d67c509fb203858ebcb2fe3f88c2aa.baas.nintendo.com": "User image delivery",
    "m-lp1.baas.nintendo.com": "User services endpoint",
    "accounts.nintendo.com": "Nintendo Account sign-in",
    "cdn.accounts.nintendo.com": "Nintendo Account static content",
    "api.accounts.nintendo.com": "Nintendo Account API",
    "c-lp1.accounts.nintendo.com": "Nintendo Account service",
    "s01.lp1.s.npln.srv.nintendo.net": "Online play STUN (address discovery)",
    "s01.lp1.u.npln.srv.nintendo.net": "Online play TURN (relay)",
    "dragons.p01.lp1.dragons.nintendo.net": "eLicense service",
    "dragonst.p01.lp1.dragons.nintendo.net": "eLicense service (variant)",
    "tigers.p01.lp1.dragons.nintendo.net": "eLicense service",
    "god.p01.lp1.penne.srv.nintendo.net": "Push notifications",
    "val.p01.lp1.penne.srv.nintendo.net": "Push notifications",
    "sun.p01.lp1.d4c.srv.nintendo.net": "System update",
    "atumn.p01.lp1.d4c.srv.nintendo.net": "System update",
    "aqua.p01.lp1.d4c.srv.nintendo.net": "System update",
    "tagaya.p01.lp1.eshop.nintendo.net": "eShop title version list (older)",
    "pegasus.p01.lp1.pegasus.srv.nintendo.net": "eShop title version list (newer)",
    "beach.p01.lp1.eshop.nintendo.net": "eShop content",
    "pearljam.p01.lp1.eshop.nintendo.net": "eShop content",
    "pushmo.p01.lp1.eshop.nintendo.net": "eShop content",
    "superfly.p01.lp1.d4c.srv.nintendo.net": "Content service",
    "veer.p01.lp1.d4c.srv.nintendo.net": "Content service",
    "atum.p01.lp1.d4c.srv.nintendo.net": "Game content data",
    "atum-img-lp1.cdn.nintendo.net": "Game content images",
    "storage.p01.lp1.scsi.srv.nintendo.net": "Online save storage",
    "policy.p01.lp1.scsi.srv.nintendo.net": "Online save storage policy",
    "scsi-upload-lp1.s3.us-west-2.amazonaws.com": "Online save upload (AWS storage)",
    "receive.p01.lp1.dg.srv.nintendo.net": "Telemetry: play data report",
    "receive.p01.lp1.er.srv.nintendo.net": "Telemetry: error report",
    "nncs1.p01.lp1.n.n.srv.nintendo.net": "NAT check",
    "nncs2.p01.lp1.n.n.srv.nintendo.net": "NAT check",
    "nncs1-lp1.n.n.srv.nintendo.net": "NAT check",
    "nncs2-lp1.n.n.srv.nintendo.net": "NAT check",
    "transfer.p01.lp1.banco.srv.nintendo.net": "System transfer",
    "download.p01.lp1.banco.srv.nintendo.net": "System transfer download",
    "app.lp1.five.nintendo.net": "Online play invitations",
    "list.p01.lp1.bcat.srv.nintendo.net": "News list",
    "topics.p01.lp1.bcat.srv.nintendo.net": "News topics",
    "data.p01.lp1.bcat.srv.nintendo.net": "News data",
    "web.p01.lp1.bcat.srv.nintendo.net": "News web",
    "enishi.p01.lp1.idobata.srv.nintendo.net": "Game chat",
    "sebumi.p01.lp1.idobata.srv.nintendo.net": "Game chat",
    "api.p01.lp1.nega.srv.nintendo.net": "Album upload API",
    "nega-lp1-upload.s3.us-east-1.amazonaws.com": "Album upload storage (AWS)",
    "bvc.p01.lp1.bvc.srv.nintendo.net": "Browser version check",
    "idbe-p01.cdn.nintendo.net": "Icon data",
    "nemof.p01.lp1.nemo.srv.nintendo.net": "eShop videos",
    "gw.p01.lp1.vermillion.srv.nintendo.net": "Virtual game cards",
    "p01.lp1.znma.srv.nintendo.net": "Parental controls",
    "capi.lp1.op2.nintendo.net": "NSO membership check",
    "p01.lp1.savanna.srv.nintendo.net": "eShop",
    "lp1.nso.nintendo.net": "Nintendo Switch Online app",
    "fw-api.lp1.nso.nintendo.net": "NSO rewards",
    "service-status.p01.lp1.smn.srv.nintendo.net": "Service status",
    "api.p01.lp1.tabiji.srv.nintendo.net": "Play statistics",
}

# (prefix, suffix, label), most specific first. Names that match a wildcard
# entry in the community list are labelled as that entry describes them.
_PATTERNS = (
    ("npln-lp1-latency-", ".lp1.t.npln.srv.nintendo.net", "Online play latency measurement"),
    ("", ".lp1.t.npln.srv.nintendo.net", "Online game server"),
    ("fro-", ".p01.lp1.penne.srv.nintendo.net", "Push notifications (per device)"),
    ("", ".p01.lp1.sprofile.srv.nintendo.net", "Not documented on the community list"),
    ("", ".p01.lp1.p01-aaab.srv.nintendo.net", "Not documented on the community list"),
    ("", ".p01.lp1.civil.nintendo.net", "Not documented on the community list"),
    ("", ".p01.lp1.ss.nintendo.net", "Not documented on the community list"),
    ("", ".p01.lp1.kanawa.srv.nintendo.net", "Not documented on the community list"),
)


def describe(hostname):
    """Return the label for a Switch 2 server name, or None when it is not on the list."""
    name = hostname.rstrip(".").lower()
    if name in _EXACT:
        return _EXACT[name]
    for prefix, suffix, label in _PATTERNS:
        if name.startswith(prefix) and name.endswith(suffix):
            return label
    return None
