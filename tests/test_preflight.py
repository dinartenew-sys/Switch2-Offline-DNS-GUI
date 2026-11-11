"""Offline tests for the pure parts of the setup check. Nothing is read from Windows.

Run from the app folder:  python -m unittest discover -s tests
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from switch2_preflight import (  # noqa: E402
    _direct_cable_routes, _dual_network_routes, _ethernet, _firewall, _isolation, _target_route,
)

HOST, SWITCH = "192.168.77.1", "192.168.77.2"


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
