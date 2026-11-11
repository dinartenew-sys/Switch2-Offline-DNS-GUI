"""Offline tests for the pure parts of the setup check. Nothing is read from Windows.

Run from the app folder:  python -m unittest discover -s tests
"""
import ctypes
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import switch2_netapi  # noqa: E402
from switch2_preflight import (  # noqa: E402
    _direct_cable_routes, _dual_network_routes, _ethernet, _firewall, _firewall_rule, _isolation, _target_route,
    check_target_route, read_firewall_rules,
)

HOST, SWITCH = "192.168.77.1", "192.168.77.2"
WINDOWS = os.name == "nt"


def _adapter(ip, prefix, *, name="Ethernet", status="Up", kind="Ethernet", state="Preferred"):
    return [{"id": "00000000-0000-0000-0000-000000000001", "name": name, "type": kind,
             "status": status, "ipv6_index": 1, "ipv4_gateways": [],
             "addresses": [{"ip": ip, "prefix": prefix, "state": state}], "configured": []}]


class EthernetPrefixTests(unittest.TestCase):
    def test_default_prefix_passes_on_a_slash_24(self):
        self.assertEqual(_ethernet(_adapter(HOST, 24), HOST)[0], "pass")

    def test_custom_prefix_passes_when_it_matches(self):
        state, detail = _ethernet(_adapter("10.0.0.1", 30), "10.0.0.1", prefix=30)
        self.assertEqual(state, "pass")
        self.assertIn("/30", detail)

    def test_prefix_mismatch_fails_and_names_the_expected_mask(self):
        state, detail = _ethernet(_adapter("10.0.0.1", 24), "10.0.0.1", prefix=30)
        self.assertEqual(state, "fail")
        self.assertIn("255.255.255.252", detail)


def rule(name, port, protocol, interface=("Any",)):
    return {"name": name, "group": "Switch2 Offline DNS GUI", "enabled": "True", "direction": "Inbound",
            "action": "Allow", "protocol": protocol, "port": port, "local": [HOST], "remote": [SWITCH],
            "interface": list(interface)}


RULES = [rule("Switch2OfflineDnsGui-53Udp", "53", "UDP"), rule("Switch2OfflineDnsGui-80Tcp", "80", "TCP")]
SCOPED = [rule("Switch2OfflineDnsGui-53Udp", "53", "UDP", ("USB Ethernet",)),
          rule("Switch2OfflineDnsGui-80Tcp", "80", "TCP", ("USB Ethernet",))]


class DirectCableRouteTests(unittest.TestCase):
    def test_ipv6_route_on_the_switch_adapter_explains_the_router_and_the_fix(self):
        state, detail = _direct_cable_routes({"IPv6 on Ethernet"}, "Ethernet", [])
        self.assertEqual(state, "warn")
        self.assertIn("A router on the Switch's cable gives Ethernet an IPv6 internet route", detail)
        self.assertIn("Apply can't remove", detail)
        self.assertIn("Connect the dock straight to this PC", detail)
        self.assertNotIn("clear the wired gateway", detail)

    def test_other_routes_are_listed_after_the_switch_adapter(self):
        state, detail = _direct_cable_routes({"IPv6 on Ethernet", "IPv4 on WiFi"}, "Ethernet", [])
        self.assertEqual(state, "warn")
        self.assertIn("Also: IPv4 on WiFi.", detail)

    def test_routes_only_on_other_adapters_keep_the_disconnect_advice(self):
        state, detail = _direct_cable_routes({"IPv4 on WiFi"}, "Ethernet", [])
        self.assertEqual(state, "warn")
        self.assertIn("Disconnect other networks", detail)

    def test_no_routes_passes_and_unreadable_is_unknown(self):
        self.assertEqual(_direct_cable_routes(set(), "Ethernet", [])[0], "pass")
        self.assertEqual(_direct_cable_routes(set(), "Ethernet", ["IPv6"])[0], "unknown")


class DualNetworkRouteTests(unittest.TestCase):
    def test_internet_on_another_adapter_passes(self):
        state, detail = _dual_network_routes({"IPv4 on Ethernet", "IPv6 on Ethernet"}, "USB Ethernet", [])
        self.assertEqual(state, "pass")
        self.assertIn("Internet stays on Ethernet", detail)

    def test_route_on_the_offline_adapter_fails(self):
        state, detail = _dual_network_routes({"IPv4 on USB Ethernet", "IPv6 on Ethernet"}, "USB Ethernet", [])
        self.assertEqual(state, "fail")
        self.assertIn("offline adapter USB Ethernet has a default route", detail)

    def test_no_routes_passes(self):
        self.assertEqual(_dual_network_routes(set(), "USB Ethernet", [])[0], "pass")

    def test_unreadable_family_without_routes_is_unknown(self):
        self.assertEqual(_dual_network_routes(set(), "USB Ethernet", ["IPv6"])[0], "unknown")

    def test_allowed_ipv4_route_with_unreadable_ipv6_is_unknown(self):
        # Finding 2: an unread family could hold a route on the offline adapter.
        self.assertEqual(_dual_network_routes({"IPv4 on WiFi"}, "USB Ethernet", ["IPv6"])[0], "unknown")

    def test_allowed_ipv6_route_with_unreadable_ipv4_is_unknown(self):
        self.assertEqual(_dual_network_routes({"IPv6 on WiFi"}, "USB Ethernet", ["IPv4"])[0], "unknown")

    def test_route_on_the_offline_adapter_still_fails_when_a_family_is_unreadable(self):
        self.assertEqual(_dual_network_routes({"IPv4 on USB Ethernet"}, "USB Ethernet", ["IPv6"])[0], "fail")


class FirewallScopeTests(unittest.TestCase):
    def test_rules_must_open_the_listener_ports_in_use(self):
        self.assertEqual(_firewall(RULES, HOST, SWITCH, dns_port=53, http_port=80)[0], "pass")
        state, detail, _present = _firewall(RULES, HOST, SWITCH, dns_port=5353, http_port=8080)
        self.assertEqual(state, "warn")
        self.assertIn("UDP 5353", detail)

    def test_unscoped_rules_pass_in_direct_cable_mode(self):
        self.assertEqual(_firewall(RULES, HOST, SWITCH)[0], "pass")

    def test_dual_network_mode_requires_rules_tied_to_the_offline_adapter(self):
        state, detail, present = _firewall(RULES, HOST, SWITCH, "USB Ethernet")
        self.assertEqual(state, "warn")
        self.assertIn("scope changed", detail)
        self.assertEqual(len(present), 2)
        state, detail, _ = _firewall(SCOPED, HOST, SWITCH, "USB Ethernet")
        self.assertEqual(state, "pass")
        self.assertIn("on USB Ethernet only", detail)


STORED_DNS_RULE = ("v2.33|Action=Allow|Active=TRUE|Dir=In|Protocol=17|LPort=53|LA4=192.168.77.1|RA4=192.168.77.2|"
                   "Name=Switch2 Offline DNS Local Only|Desc=Allows the Switch 2 in|EmbedCtxt=Switch2 Offline DNS GUI|")
STORED_HTTP_RULE = STORED_DNS_RULE.replace("Protocol=17|LPort=53", "Protocol=6|LPort=80")
USB_GUID = "{4C2F0D50-2EE1-4C2C-9C9E-0409E24E1AD4}"


class FirewallStoreTests(unittest.TestCase):
    """The persistent store's rule strings read like the rows Get-NetFirewallRule gave."""

    def test_the_app_rules_as_windows_stores_them_pass(self):
        row = _firewall_rule("Switch2OfflineDnsGui-53Udp", STORED_DNS_RULE)
        self.assertEqual(row, {"name": "Switch2OfflineDnsGui-53Udp", "group": "Switch2 Offline DNS GUI",
                               "enabled": "True", "direction": "Inbound", "action": "Allow", "protocol": "17",
                               "port": "53", "local": [HOST], "remote": [SWITCH], "interface": ["Any"]})
        rows = [row, _firewall_rule("Switch2OfflineDnsGui-80Tcp", STORED_HTTP_RULE)]
        self.assertEqual(_firewall(rows, HOST, SWITCH)[0], "pass")
        self.assertEqual(_firewall(rows, HOST, SWITCH, "USB Ethernet")[0], "warn")

    def test_unrestricted_scopes_read_any_and_the_other_states_are_told_apart(self):
        row = _firewall_rule("x", "v2.33|Action=Block|Active=FALSE|Dir=Out|Name=x|")
        self.assertEqual((row["enabled"], row["direction"], row["action"], row["group"]),
                         ("False", "Outbound", "Block", None))
        self.assertEqual((row["protocol"], row["port"], row["local"], row["remote"], row["interface"]),
                         ("Any", "Any", ["Any"], ["Any"], ["Any"]))

    def test_interface_guids_become_adapter_names_and_unknown_ones_stay_as_they_are(self):
        names = {USB_GUID: "USB Ethernet"}
        stored = STORED_DNS_RULE.replace("|Name=", f"|IF={USB_GUID}|IF={{00000000-0000-0000-0000-000000000009}}|Name=")
        row = _firewall_rule("x", stored, names.get)
        self.assertEqual(row["interface"], ["USB Ethernet", "00000000-0000-0000-0000-000000000009"])
        scoped = [_firewall_rule("Switch2OfflineDnsGui-53Udp", STORED_DNS_RULE.replace("|Name=", f"|IF={USB_GUID}|Name="),
                                 names.get),
                  _firewall_rule("Switch2OfflineDnsGui-80Tcp", STORED_HTTP_RULE.replace("|Name=", f"|IF={USB_GUID}|Name="),
                                 names.get)]
        self.assertEqual(_firewall(scoped, HOST, SWITCH, "USB Ethernet")[0], "pass")

    def test_several_ports_or_addresses_are_all_listed_so_a_widened_rule_cannot_pass(self):
        stored = STORED_DNS_RULE.replace("LPort=53|LA4=192.168.77.1|RA4=192.168.77.2",
                                         "LPort=53|LPort=5353|LA4=192.168.77.1|LA6=fe80::1|RA4=LocalSubnet|RA6=LocalSubnet")
        row = _firewall_rule("Switch2OfflineDnsGui-53Udp", stored)
        self.assertEqual((row["port"], row["local"], row["remote"]),
                         ("53 5353", [HOST, "fe80::1"], ["LocalSubnet", "LocalSubnet"]))
        state, detail, _present = _firewall([row, _firewall_rule("Switch2OfflineDnsGui-80Tcp", STORED_HTTP_RULE)],
                                            HOST, SWITCH)
        self.assertEqual(state, "warn")
        self.assertIn("scope changed: UDP 53", detail)


@unittest.skipUnless(WINDOWS, "reads this PC's networking")
class WindowsReadTests(unittest.TestCase):
    """Read-only reads of this PC: nothing is changed, and only loopback is looked up."""

    def test_structures_have_the_sizes_the_windows_sdk_defines(self):
        for structure, size in switch2_netapi.EXPECTED_SIZES.items():
            self.assertEqual(ctypes.sizeof(structure), size, structure.__name__)

    def test_a_rule_that_is_not_installed_is_simply_not_listed(self):
        self.assertEqual(read_firewall_rules(("Switch2OfflineDnsGui-NoSuchRule",)), [])

    def test_loopback_is_reached_directly_on_the_loopback_interface(self):
        route = switch2_netapi.best_route("127.0.0.1")
        self.assertEqual((route["source_ip"], route["next_hop"]), ("127.0.0.1", "0.0.0.0"))
        loopback = [row for row in switch2_netapi.ipv4_addresses() if row["ip"] == "127.0.0.1"]
        self.assertEqual(len(loopback), 1)
        self.assertEqual((loopback[0]["prefix"], loopback[0]["index"]), (8, route["index"]))
        self.assertEqual(check_target_route("127.0.0.1", 8, "127.0.0.1")[::2], ("pass", route["index"]))


class IsolationTests(unittest.TestCase):
    def test_clean_pc_passes(self):
        data = {"ip_enable_router": 0, "forwarding": [{"name": "Ethernet", "family": "IPv4", "forwarding": False}],
                "shared": [], "sharing_readable": True}
        self.assertEqual(_isolation(data)[0], "pass")

    def test_each_leak_path_fails(self):
        for data, phrase in (
            ({"ip_enable_router": 1, "forwarding": [], "shared": [], "sharing_readable": True}, "IP routing"),
            ({"ip_enable_router": 0, "forwarding": [{"name": "WiFi", "family": "IPv6", "forwarding": True}],
              "shared": [], "sharing_readable": True}, "orwarding is enabled on WiFi (IPv6)"),
            ({"ip_enable_router": 0, "forwarding": [], "shared": ["Ethernet"], "sharing_readable": True},
             "Internet Connection Sharing is on for Ethernet"),
        ):
            with self.subTest(phrase=phrase):
                state, detail = _isolation(data)
                self.assertEqual(state, "fail")
                self.assertIn(phrase, detail)

    def test_unreadable_sharing_is_a_warning(self):
        data = {"ip_enable_router": 0, "forwarding": [], "shared": [], "sharing_readable": False}
        self.assertEqual(_isolation(data)[0], "warn")



def _route(index=7, source=HOST, next_hop="0.0.0.0", extra=()):
    addresses = [{"ip": HOST, "prefix": 24, "index": 7, "alias": "Ethernet"},
                 {"ip": "192.168.0.20", "prefix": 24, "index": 9, "alias": "WiFi"}, *extra]
    return {"source_ip": source, "index": index, "alias": "Ethernet" if index == 7 else "VPN",
            "destination": "192.168.77.0/24", "next_hop": next_hop, "addresses": addresses}


class TargetRouteTests(unittest.TestCase):
    def test_direct_route_on_the_offline_adapter_passes_with_its_index(self):
        self.assertEqual(_target_route(_route(), HOST, 24, SWITCH)[::2], ("pass", 7))

    def test_overlapping_subnet_on_another_adapter_fails(self):
        overlap = ({"ip": "192.168.77.50", "prefix": 24, "index": 9, "alias": "WiFi"},)
        state, detail, index = _target_route(_route(extra=overlap), HOST, 24, SWITCH)
        self.assertEqual((state, index), ("fail", None))
        self.assertIn("WiFi also has an address in the Switch's subnet", detail)

    def test_wider_subnet_elsewhere_that_contains_the_switch_fails(self):
        wide = ({"ip": "192.168.0.5", "prefix": 16, "index": 12, "alias": "Hotspot"},)
        self.assertEqual(_target_route(_route(extra=wide), HOST, 24, SWITCH)[0], "fail")

    def test_more_specific_route_through_a_vpn_fails(self):
        state, detail, _ = _target_route(_route(index=21, source="10.8.0.2"), HOST, 24, SWITCH)
        self.assertEqual(state, "fail")
        self.assertIn("through VPN from 10.8.0.2", detail)

    def test_route_through_a_gateway_fails(self):
        self.assertEqual(_target_route(_route(next_hop="192.168.77.254"), HOST, 24, SWITCH)[0], "fail")

    def test_missing_route_is_unknown(self):
        data = _route()
        data["index"] = data["source_ip"] = None
        self.assertEqual(_target_route(data, HOST, 24, SWITCH)[0], "unknown")

    def test_profile_address_missing_fails(self):
        data = _route()
        data["addresses"] = data["addresses"][1:]
        self.assertEqual(_target_route(data, HOST, 24, SWITCH)[0], "fail")


class BridgeIsolationTests(unittest.TestCase):
    CLEAR = {"ip_enable_router": 0, "forwarding": [], "shared": [], "sharing_readable": True,
             "bridged": [], "bridge_readable": True}

    def test_nothing_linking_the_networks_passes(self):
        self.assertEqual(_isolation(self.CLEAR)[0], "pass")

    def test_a_network_bridge_fails_and_names_its_members(self):
        state, detail = _isolation({**self.CLEAR, "bridged": ["Ethernet", "WiFi"]})
        self.assertEqual(state, "fail")
        self.assertIn("network bridge includes Ethernet, WiFi", detail)

    def test_unreadable_bridging_or_sharing_does_not_pass(self):
        for key in ("bridge_readable", "sharing_readable"):
            with self.subTest(key=key):
                self.assertEqual(_isolation({**self.CLEAR, key: False})[0], "warn")


if __name__ == "__main__":
    unittest.main()
