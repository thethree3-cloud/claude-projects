"""Slice 7: exposure to the local network.

This PC: which listening ports the firewall lets other devices reach (exposure.py).
Other devices: opt-in --discover with nmap, limited by scope.py.
All data is fictional; nmap and Windows are never called.
"""

import subprocess
import unittest
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from unittest import mock

import checks
import exposure
import netscan
import redact
import report_html
import runner
import scan
import scope
import snapshot
from test_slice1 import fake_run

NOW = datetime(2026, 11, 25, 12, 0, 0, tzinfo=timezone.utc)
NMAP_FIXTURES = Path(__file__).parent / "fixtures" / "nmap"

WIFI = {"interface": "Wi-Fi", "address": "192.168.1.20", "prefix": 24, "category": "Private", "gateway": "192.168.1.1"}
WSL = {"interface": "vEthernet (WSL (Hyper-V firewall))", "address": "172.28.0.1", "prefix": 20,
       "category": None, "gateway": None}


def profiles(enabled=True, default="block", rules_apply=True):
    return [{"profile": n, "enabled": enabled, "default_inbound": default, "inbound_rules_apply": rules_apply}
            for n in ("Domain", "Private", "Public")]


def rule(action="allow", profiles_=("any",), protocol="TCP", ports=("445",), program="Any",
         service="Any", remote=("Any",), name="test rule"):
    return {"name": name, "action": action, "profiles": list(profiles_), "protocol": protocol,
            "local_ports": list(ports), "program": program, "service": service, "remote_addresses": list(remote)}


def listener(port=445, address="0.0.0.0", process="System", path=None, pid=4):
    return {"proto": "tcp", "address": address, "port": port, "pid": pid, "process": process, "process_path": path}


def verdict(lst, rules, prof=None, interfaces=(WIFI, WSL), pids=None):
    return exposure.assess(lst, rules, prof or profiles(), list(interfaces), pids or {})


class InterfaceTests(unittest.TestCase):
    def test_wsl_adapter_and_unprofiled_adapters_are_not_the_lan(self):
        self.assertEqual(exposure.lan_interfaces([WIFI, WSL]), [WIFI])
        self.assertEqual([str(n) for n in exposure.lan_networks([WIFI, WSL])], ["192.168.1.0/24"])

    def test_link_local_is_ignored(self):
        apipa = {**WIFI, "address": "169.254.3.4", "prefix": 16}
        self.assertEqual(exposure.lan_interfaces([apipa]), [])

    def test_domain_category_maps_to_domain_profile(self):
        self.assertEqual(exposure.profile_of("DomainAuthenticated"), "domain")


class ExposureTests(unittest.TestCase):
    def test_firewall_off_makes_everything_reachable(self):
        v = verdict(listener(), [], profiles(enabled=False))
        self.assertEqual(v["verdict"], "reachable")
        self.assertIn("firewall is off", v["reason"])

    def test_no_rule_means_blocked_by_default(self):
        self.assertEqual(verdict(listener(), [])["verdict"], "blocked")

    def test_matching_allow_rule_names_the_rule(self):
        v = verdict(listener(), [rule(name="File and Printer Sharing (SMB-In)")])
        self.assertEqual((v["verdict"], v["rule"], v["from"]), ("reachable", "File and Printer Sharing (SMB-In)", "lan"))

    def test_rule_for_another_profile_does_not_count(self):
        public_wifi = {**WIFI, "category": "Public"}
        v = verdict(listener(), [rule(profiles_=("private",))], interfaces=[public_wifi])
        self.assertEqual(v["verdict"], "blocked")

    def test_block_rule_beats_allow_rule(self):
        v = verdict(listener(), [rule(), rule(action="block", name="block smb")])
        self.assertEqual((v["verdict"], v["rule"]), ("blocked", "block smb"))

    def test_block_all_incoming_ignores_allow_rules(self):
        self.assertEqual(verdict(listener(), [rule()], profiles(rules_apply=False))["verdict"], "blocked")

    def test_default_allow_profile(self):
        self.assertEqual(verdict(listener(), [], profiles(default="allow"))["verdict"], "reachable")

    def test_udp_rule_does_not_open_a_tcp_port(self):
        self.assertEqual(verdict(listener(), [rule(protocol="UDP")])["verdict"], "blocked")

    def test_port_ranges_and_rpc_keywords(self):
        self.assertEqual(verdict(listener(port=8080), [rule(ports=("8000-8100",))])["verdict"], "reachable")
        self.assertEqual(verdict(listener(port=135), [rule(ports=("RPCEPMap",))])["verdict"], "reachable")
        self.assertEqual(verdict(listener(port=49668), [rule(ports=("RPC",))])["verdict"], "reachable")
        self.assertEqual(verdict(listener(port=5040), [rule(ports=("RPC",))])["verdict"], "blocked")
        # Keywords this module doesn't understand never count as an allow.
        self.assertEqual(verdict(listener(port=2869), [rule(ports=("PlayToDiscovery",))])["verdict"], "blocked")

    def test_program_paths_compare_after_expanding_variables(self):
        svc = listener(port=7680, process="svchost", path="C:\\WINDOWS\\System32\\svchost.exe", pid=900)
        r = rule(ports=("7680",), program="%SystemRoot%\\system32\\svchost.exe")
        self.assertEqual(verdict(svc, [r])["verdict"], "reachable")
        other = rule(ports=("7680",), program="C:\\Program Files\\Other\\other.exe")
        self.assertEqual(verdict(svc, [other])["verdict"], "blocked")

    def test_system_program_matches_the_kernel_listener(self):
        self.assertEqual(verdict(listener(), [rule(program="System")])["verdict"], "reachable")
        app = listener(process="app", path="C:\\Program Files\\App\\app.exe", pid=50)
        self.assertEqual(verdict(app, [rule(program="System")])["verdict"], "blocked")

    def test_service_rule_counts_only_for_that_services_process(self):
        r = rule(ports=("Any",), program="%SystemRoot%\\system32\\svchost.exe", service="DoSvc")
        mine = listener(port=7680, process="svchost", path="C:\\Windows\\system32\\svchost.exe", pid=900)
        other = {**mine, "port": 5040, "pid": 901}
        pids = {"DoSvc": 900, "CDPSvc": 901}
        self.assertEqual(verdict(mine, [r], pids=pids)["verdict"], "reachable")
        self.assertEqual(verdict(other, [r], pids=pids)["verdict"], "blocked")
        # Case doesn't matter; a service that isn't running opened nothing.
        self.assertEqual(verdict(mine, [{**r, "service": "dosvc"}], pids=pids)["verdict"], "reachable")
        self.assertEqual(verdict(mine, [{**r, "service": "Stopped"}], pids=pids)["verdict"], "blocked")

    def test_remote_address_scope(self):
        self.assertEqual(verdict(listener(), [rule(remote=("LocalSubnet",))])["from"], "lan")
        self.assertEqual(verdict(listener(), [rule(remote=("192.168.0.0/255.255.0.0",))])["from"], "lan")
        self.assertEqual(verdict(listener(), [rule(remote=("192.168.1.50",))])["from"], "some")
        self.assertEqual(verdict(listener(), [rule(remote=("192.168.1.10-192.168.1.20",))])["from"], "some")
        self.assertEqual(verdict(listener(), [rule(remote=("10.9.0.0/16",))])["verdict"], "blocked")
        self.assertEqual(verdict(listener(), [rule(remote=("DefaultGateway",))])["verdict"], "blocked")

    def test_narrow_block_rule_does_not_hide_a_wide_allow(self):
        rules = [rule(), rule(action="block", remote=("192.168.1.99",))]
        self.assertEqual(verdict(listener(), rules)["verdict"], "reachable")

    # Shapes from the live admin dump (2026-11-30): PowerShell shows these as "any port".
    def test_app_package_rule_does_not_open_ordinary_programs(self):
        web_viewer = {**rule(protocol="Any", ports=("Any",), name="Desktop App Web Viewer"),
                      "id": "Microsoft.Win32WebViewHost_cw5n1h2txyewy-In-Allow-ServerCapability",
                      "owner": "S-1-5-18"}
        public = [{**WIFI, "category": "Public"}]
        for lst in (listener(445), listener(49664, process="lsass"), listener(16992, process="LMS")):
            self.assertEqual(verdict(lst, [web_viewer], interfaces=public)["verdict"], "blocked")

    def test_wifi_direct_and_teredo_rules_do_not_open_the_regular_network(self):
        public = [{**WIFI, "category": "Public"}]
        wfd = {**rule(protocol="Any", ports=("Any",), program=r"C:\WINDOWS\system32\spoolsv.exe",
                      name="Wi-Fi Direct Spooler Use (In)"), "id": "WFDPRINT-SPOOL-In-Active"}
        cdp = {**rule(ports=("Any",), program=r"C:\WINDOWS\system32\svchost.exe",
                      name="Connected Devices Platform - Wi-Fi Direct Transport (TCP-In)"), "id": "CDPSvc-WFD-In-TCP"}
        teredo = {**rule(ports=("Any",), program="System", name="Network Discovery for Teredo (UPnP-In)"),
                  "id": "NETDIS-UPnPHost-In-TCP-Teredo"}
        spool = listener(49668, process="spoolsv", path=r"C:\WINDOWS\system32\spoolsv.exe")
        svc = listener(5040, process="svchost", path=r"C:\WINDOWS\system32\svchost.exe")
        for lst in (spool, svc, listener(445)):
            self.assertEqual(verdict(lst, [wfd, cdp, teredo], interfaces=public)["verdict"], "blocked")
        self.assertIsNotNone(exposure.special_scope(teredo))

    def test_ordinary_any_port_rule_still_counts(self):
        # Delivery Optimization is a real, ordinary allow rule: it must still be reported.
        do = {**rule(ports=("7680",), program=r"C:\WINDOWS\system32\svchost.exe",
                     name="Delivery Optimization (TCP-In)"), "id": "DeliveryOptimization-TCP-In", "owner": None}
        svc = listener(7680, process="svchost", path=r"C:\WINDOWS\system32\svchost.exe")
        self.assertIsNone(exposure.special_scope(do))
        self.assertEqual(verdict(svc, [do], interfaces=[{**WIFI, "category": "Public"}])["verdict"], "reachable")

    def test_listener_on_wsl_adapter_or_one_address_is_not_on_lan(self):
        self.assertEqual(verdict(listener(address="172.28.0.1"), [rule()])["verdict"], "not_on_lan")
        self.assertEqual(verdict(listener(address="192.168.1.20"), [rule()])["verdict"], "reachable")


def snap_with(listeners, rules, prof=None, interfaces=(WIFI,), pids=None, rules_ok=True):
    s = snapshot.build_snapshot(fake_run(), now=NOW)
    s["sections"]["listening_ports"] = {"ok": True, "error": None, "items": listeners}
    s["sections"]["firewall"] = {"ok": True, "error": None, "items": prof or profiles()}
    s["sections"]["network_interfaces"] = {"ok": True, "error": None, "items": list(interfaces)}
    s["sections"]["firewall_rules"] = (
        {"ok": True, "error": None, "items": rules, "service_pids": pids or {}} if rules_ok
        else {"ok": False, "error": "needs admin rights", "items": []})
    return s


def lan_findings(s):
    return [f for f in checks.check_lan_exposure(s)]


class ExposureCheckTests(unittest.TestCase):
    def test_risky_port_is_medium_and_other_ports_low(self):
        s = snap_with([listener(), listener(port=8501, process="python", path="C:\\Python\\python.exe", pid=7)],
                      [rule(ports=("Any",))])
        got = {(f["subject"], f["severity"]) for f in lan_findings(s)}
        self.assertEqual(got, {("SMB file sharing, tcp/445 (System)", "medium"), ("tcp/8501 (python)", "low")})

    def test_reachable_backdoor_port_is_high(self):
        s = snap_with([listener(4444, process="svcupd", path="C:\\Users\\x\\AppData\\svcupd.exe", pid=66)],
                      [rule(ports=("4444",))])
        got = {(f["subject"], f["severity"]) for f in lan_findings(s)}
        self.assertEqual(got, {("known backdoor port, tcp/4444 (svcupd)", "high")})

    def test_only_listed_addresses_lowers_severity(self):
        s = snap_with([listener()], [rule(remote=("192.168.1.50",))])
        self.assertEqual([f["severity"] for f in lan_findings(s)], ["low"])

    def test_ipv4_and_ipv6_copies_of_one_listener_count_once(self):
        s = snap_with([listener(), listener(address="::")], [rule()])
        self.assertEqual(len(lan_findings(s)), 1)

    def test_loopback_and_udp_are_not_judged(self):
        udp = {**listener(), "proto": "udp"}
        s = snap_with([listener(address="127.0.0.1"), udp], [rule(ports=("Any",), protocol="Any")])
        self.assertEqual(lan_findings(s), [])

    def test_without_admin_the_rule_is_skipped_not_guessed(self):
        s = snap_with([listener()], [], rules_ok=False)
        self.assertEqual(lan_findings(s), [])

    def test_evidence_carries_the_firewall_verdict(self):
        f = lan_findings(snap_with([listener()], [rule(name="SMB-In")]))[0]
        self.assertEqual(f["evidence"]["firewall"]["rule"], "SMB-In")
        self.assertEqual(f["evidence"]["firewall"]["profile"], "private")


class CollectorTests(unittest.TestCase):
    def test_recorded_fixture_shapes(self):
        s = snapshot.build_snapshot(fake_run(), now=NOW)
        ifs = s["sections"]["network_interfaces"]["items"]
        self.assertNotIn("127.0.0.1", [i["address"] for i in ifs])
        rules = s["sections"]["firewall_rules"]
        self.assertEqual(rules["service_pids"]["TermService"], 1200)
        rdp = next(r for r in rules["items"] if "Remote Desktop" in r["name"])
        self.assertEqual((rdp["local_ports"], rdp["profiles"]), (["3389"], ["any"]))
        upd = next(r for r in rules["items"] if r["name"] == "updater")
        self.assertEqual(upd["profiles"], ["private", "public"])
        fw = {f["profile"]: f for f in s["sections"]["firewall"]["items"]}
        self.assertEqual((fw["Public"]["enabled"], fw["Private"]["default_inbound"]), (False, "block"))

    def test_not_configured_means_windows_defaults(self):
        import collectors
        rows = '[{"Name":"Public","Enabled":"NotConfigured","DefaultInboundAction":"NotConfigured",' \
               '"AllowInboundRules":"NotConfigured"}]'
        sec = collectors.collect_firewall(lambda n: runner.RunResult(n, True, rows))
        self.assertEqual(sec["items"][0], {"profile": "Public", "enabled": True, "default_inbound": "block",
                                           "inbound_rules_apply": True})

    def test_access_denied_on_rules_reads_as_needs_admin(self):
        s = snapshot.build_snapshot(fake_run({"win_firewall_rules": runner.RunResult(
            "win_firewall_rules", False, error="Get-NetFirewallPortFilter : Access is denied.")}), now=NOW)
        self.assertIn("needs admin", s["sections"]["firewall_rules"]["error"])


class ScopeTests(unittest.TestCase):
    IFS = [WIFI, WSL]

    def ok(self, *targets):
        return [str(n) for n in scope.validate(list(targets), self.IFS)]

    def refused(self, target):
        with self.assertRaises(scope.ScopeError) as cm:
            scope.validate([target], self.IFS)
        return str(cm.exception)

    def test_accepts_own_network_and_single_addresses(self):
        self.assertEqual(self.ok("192.168.1.0/24"), ["192.168.1.0/24"])
        self.assertEqual(self.ok("192.168.1.5/24", "192.168.1.0/24"), ["192.168.1.0/24"])  # normalized, deduped
        self.assertEqual(self.ok("192.168.1.30", "192.168.1.64/26"), ["192.168.1.30/32", "192.168.1.64/26"])

    def test_refuses_public_addresses(self):
        self.assertIn("not a private address", self.refused("8.8.8.0/24"))

    def test_refuses_private_networks_this_pc_is_not_on(self):
        self.assertIn("192.168.1.0/24", self.refused("10.0.0.0/24"))  # says what yours is
        self.assertIn("not on a network", self.refused("192.168.2.0/24"))

    def test_refuses_the_wsl_virtual_network(self):
        self.assertIn("not on a network", self.refused("172.28.0.0/24"))

    def test_refuses_too_big(self):
        self.assertIn("too many", self.refused("192.168.0.0/16"))

    def test_refuses_names_ipv6_and_anything_that_looks_like_a_flag(self):
        for t in ("router.local", "fe80::1", "-sC", "--script=vuln", "192.168.1.0/24 -sC",
                  "192.168.1.0/24;id", "192.168.1.256", "192.168.1.0/33", ""):
            with self.subTest(t=t):
                self.assertRaises(scope.ScopeError, scope.validate, [t], self.IFS)

    def test_no_targets_is_refused(self):
        self.assertRaises(scope.ScopeError, scope.validate, [], self.IFS)

    def test_no_connected_network_refuses_everything(self):
        with self.assertRaises(scope.ScopeError) as cm:
            scope.validate(["192.168.1.0/24"], [WSL])
        self.assertIn("none found", str(cm.exception))

    def test_suggestion(self):
        self.assertEqual(scope.suggestion(self.IFS), "192.168.1.0/24")
        self.assertIsNone(scope.suggestion([WSL]))


class NmapCommandTests(unittest.TestCase):
    FORBIDDEN = ("--script", "-sC", "-A", "-O", "-sU", "-sS", "--data", "--data-string", "-iL", "-iR",
                 "-oN", "-oG", "-oA", "--resume", "--privileged", "-D", "-S", "--spoof-mac", "--proxies")

    def test_argv_is_fixed_flags_plus_parsed_targets(self):
        import ipaddress
        nets = [ipaddress.ip_network("192.168.1.0/24")]
        d = netscan.discovery_argv(nets)
        p = netscan.ports_argv(["192.168.1.1", "192.168.1.31"])
        self.assertEqual(d[:-1], ["nmap", *netscan._DISCOVERY_FLAGS])
        self.assertEqual(d[-1], "192.168.1.0/24")
        self.assertEqual(p[-2:], ["192.168.1.1", "192.168.1.31"])
        for argv in (d, p):
            for bad in self.FORBIDDEN:
                self.assertNotIn(bad, argv)

    def test_anything_but_an_ip_never_reaches_argv(self):
        for t in ("-sC", "--script=vuln", "192.168.1.1 -A", "host.local", "::1"):
            with self.subTest(t=t):
                self.assertRaises(ValueError, netscan.ports_argv, [t])

    def test_runs_without_shell(self):
        done = subprocess.CompletedProcess([], 0, b"<nmaprun/>", b"")
        with mock.patch("netscan.subprocess.run", return_value=done) as m:
            netscan.run_nmap(["nmap", "-sn", "192.168.1.1"])
        self.assertIs(m.call_args.kwargs["shell"], False)
        self.assertIs(m.call_args.kwargs["stdin"], subprocess.DEVNULL)

    def test_missing_nmap_explains_how_to_install(self):
        with mock.patch("netscan.subprocess.run", side_effect=FileNotFoundError):
            with self.assertRaises(netscan.NmapError) as cm:
                netscan.run_nmap(["nmap"])
        self.assertIn("sudo apt install nmap", str(cm.exception))

    def test_nmap_failure_is_reported(self):
        done = subprocess.CompletedProcess([], 1, b"", b"Failed to resolve\n")
        with mock.patch("netscan.subprocess.run", return_value=done):
            with self.assertRaises(netscan.NmapError):
                netscan.run_nmap(["nmap"])


class ParseTests(unittest.TestCase):
    def test_only_up_hosts_and_open_ports(self):
        version, hosts = netscan.parse_xml((NMAP_FIXTURES / "ports.xml").read_text())
        self.assertEqual(version, "7.94")
        router = hosts[0]
        self.assertEqual(router["hostname"], "router.home.example")
        self.assertEqual([o["port"] for o in router["open_ports"]], [53, 80])  # 443 filtered: dropped
        self.assertEqual(router["open_ports"][0]["product"], "dnsmasq")

    def test_refuses_entity_declarations_and_non_nmap_xml(self):
        bomb = '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><nmaprun>&a;</nmaprun>'
        self.assertRaises(netscan.NmapError, netscan.parse_xml, bomb)
        self.assertRaises(netscan.NmapError, netscan.parse_xml, "<html></html>")
        self.assertRaises(netscan.NmapError, netscan.parse_xml, "not xml")


def fake_nmap(calls):
    def nmap(argv):
        calls.append(argv)
        name = "discovery.xml" if "-sn" in argv else "ports.xml"
        return (NMAP_FIXTURES / name).read_text()
    return nmap


PLANTED_IFS = [{"interface": "Wi-Fi", "address": "192.168.50.23", "prefix": 24, "category": "Public",
                "gateway": "192.168.50.1"}]


def discovered(calls=None):
    import ipaddress
    calls = [] if calls is None else calls
    return netscan.discover([ipaddress.ip_network("192.168.50.0/24")], PLANTED_IFS, run=fake_run(),
                            nmap=fake_nmap(calls), progress=lambda *_: None)


class DiscoverTests(unittest.TestCase):
    def test_this_pc_is_skipped_and_arp_only_devices_are_scanned(self):
        calls = []
        sec = discovered(calls)
        self.assertTrue(sec["ok"])
        self.assertEqual(sec["skipped_self"], ["192.168.50.23"])
        addrs = [d["address"] for d in sec["items"]]
        self.assertEqual(addrs, ["192.168.50.1", "192.168.50.31", "192.168.50.40", "192.168.50.77"])
        # .40 didn't answer nmap but is in Windows' neighbor list; broadcast, multicast
        # and the WSL-side neighbor are out of scope.
        d40 = next(d for d in sec["items"] if d["address"] == "192.168.50.40")
        self.assertEqual(d40["found_by"], ["in Windows' neighbor list"])
        self.assertEqual(d40["mac"], "02-00-00-00-00-40")
        port_scan = calls[1]
        self.assertNotIn("192.168.50.23", port_scan)
        self.assertNotIn("192.168.50.255", port_scan)
        self.assertEqual(sec["engine"], "nmap 7.94")

    def test_nmap_error_fails_only_this_section(self):
        def broken(argv):
            raise netscan.NmapError(netscan.INSTALL_HINT)
        import ipaddress
        sec = netscan.discover([ipaddress.ip_network("192.168.50.0/24")], PLANTED_IFS, run=fake_run(),
                               nmap=broken, progress=lambda *_: None)
        self.assertFalse(sec["ok"])
        self.assertIn("apt install nmap", sec["error"])


def planted_with_devices():
    s = snapshot.build_snapshot(fake_run(), now=NOW)
    s["sections"]["lan_devices"] = discovered()
    return s


class DeviceCheckTests(unittest.TestCase):
    def test_inventory_and_risky_services(self):
        found = checks.check_lan_devices(planted_with_devices())
        inv = [f for f in found if f["check"] == "NET-DEVICES-FOUND"]
        self.assertEqual((len(inv), inv[0]["severity"]), (1, "info"))
        self.assertIn("4 device(s)", inv[0]["subject"])
        risky = {(f["evidence"]["port"], f["severity"]) for f in found if f["check"] == "NET-DEVICE-RISKY-SERVICE"}
        # Telnet on the camera is high; SSH and file sharing on the NAS are normal enough to be low;
        # the router's DNS and web page aren't flagged.
        self.assertEqual(risky, {(23, "high"), (22, "low"), (445, "low")})

    def test_no_discovery_no_device_findings(self):
        self.assertEqual(checks.check_lan_devices(snapshot.build_snapshot(fake_run(), now=NOW)), [])


class RedactAndReportTests(unittest.TestCase):
    def test_device_names_are_redacted(self):
        s = planted_with_devices()
        red = redact.Redactor(s)
        text = red.text("Telnet on Sams-NAS.home.example and Sams-NAS")
        self.assertNotIn("Sams-NAS", text)
        self.assertIn("<device-", text)

    def test_hostile_device_name_cannot_inject_html(self):
        s = planted_with_devices()
        page = report_html.render(s, checks.run_checks(s))

        class Tags(HTMLParser):
            def __init__(self):
                super().__init__()
                self.scripts = 0

            def handle_starttag(self, tag, attrs):
                if tag == "script" and not dict(attrs).get("nonce"):
                    self.scripts += 1

        p = Tags()
        p.feed(page)
        self.assertEqual(p.scripts, 0)
        self.assertIn("&lt;script&gt;alert(1)", page)


class ScanCliTests(unittest.TestCase):
    def test_bad_target_stops_before_anything_is_collected(self):
        import collectors
        with mock.patch.object(collectors, "collect_network_interfaces",
                               return_value={"ok": True, "items": [WIFI]}), \
             mock.patch("snapshot.build_snapshot") as build, \
             mock.patch("sys.stderr"):
            code = scan.main(["--discover", "8.8.8.0/24", "--no-baseline"])
        self.assertEqual(code, 2)
        build.assert_not_called()

    def test_discover_and_from_snapshot_conflict(self):
        with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            scan.main(["--discover", "192.168.1.0/24", "--from-snapshot", "x.json"])


class FixtureSafetyTests(unittest.TestCase):
    def test_nmap_fixtures_are_fictional(self):
        for f in NMAP_FIXTURES.glob("*.xml"):
            self.assertIn("Fictional", f.read_text())


if __name__ == "__main__":
    unittest.main()


class NewDeviceTests(unittest.TestCase):
    def _snap(self, devices, scope=("192.168.1.0/24",)):
        return {"sections": {"lan_devices": {"ok": True, "scope": list(scope), "items": devices}}}

    def _dev(self, address, mac=None, ports=(), hostname=None):
        return {"address": address, "mac": mac, "hostname": hostname,
                "open_ports": [{"port": p, "service": "x"} for p in ports]}

    def test_only_unseen_devices_are_new_and_mac_follows_a_new_ip(self):
        import baseline
        old = self._snap([self._dev("192.168.1.1", "AA-BB"), self._dev("192.168.1.5", "CC-DD")])
        new = self._snap([self._dev("192.168.1.1", "aa-bb"), self._dev("192.168.1.9", "CC-DD"),
                          self._dev("192.168.1.30", ports=(22,)), self._dev("192.168.1.31")])
        got = {(f["subject"], f["severity"]) for f in baseline.new_device_findings(new, old, "old")}
        self.assertEqual(got, {("192.168.1.30", "low"), ("192.168.1.31", "info")})

    def test_missing_hardware_address_falls_back_to_ip(self):
        # Live 2026-11-30: devices with no MAC in the first scan got one in the second.
        import baseline
        old = self._snap([self._dev("192.168.1.2"), self._dev("192.168.1.3", "AA-AA")])
        new = self._snap([self._dev("192.168.1.2", "BB-BB"), self._dev("192.168.1.3", "CC-CC"),
                          self._dev("192.168.1.4", "DD-DD")])
        got = {f["subject"] for f in baseline.new_device_findings(new, old, "old")}
        # .2: only one side has a MAC, same IP -> seen. .3: different hardware on the same IP -> new.
        self.assertEqual(got, {"192.168.1.3", "192.168.1.4"})

    def test_different_scope_or_no_discovery_compares_nothing(self):
        import baseline
        old = self._snap([], scope=("192.168.0.0/24",))
        new = self._snap([self._dev("192.168.1.30")])
        self.assertEqual(baseline.new_device_findings(new, old, "old"), [])
        self.assertEqual(baseline.new_device_findings(new, {"sections": {}}, "old"), [])

    def test_previous_discovery_skips_scans_without_discovery(self):
        import baseline, json, tempfile
        with tempfile.TemporaryDirectory() as d:
            def save(name, sections):
                Path(d, name).write_text(json.dumps({"collected_at": "x", "sections": sections}))
            save("snapshot_1.json", {"lan_devices": {"ok": True, "scope": ["192.168.1.0/24"], "items": []}})
            save("snapshot_2.json", {})
            save("snapshot_3.json", {"lan_devices": {"ok": True, "scope": ["10.0.0.0/24"], "items": []}})
            with mock.patch.object(baseline.snapshot_mod, "load_snapshot",
                                   side_effect=lambda p: json.loads(Path(p).read_text())):
                got = baseline.previous_discovery_path(d, Path(d, "snapshot_4.json"), ["192.168.1.0/24"])
            self.assertEqual(Path(got).name, "snapshot_1.json")


class DevicesTableTests(unittest.TestCase):
    def test_table_lists_devices_marks_new_and_escapes_names(self):
        import baseline
        snap = {"collected_at": "2026-11-30T00:00:00Z", "sections": {
            "host": {"ok": True, "items": [{"is_admin": True}]},
            "lan_devices": {"ok": True, "scope": ["192.168.1.0/24"], "items": [
                {"address": "192.168.1.10", "mac": None, "hostname": "<script>x</script>", "open_ports": []},
                {"address": "192.168.1.2", "mac": None, "hostname": None,
                 "open_ports": [{"port": 3306, "service": "mysql", "product": "MySQL"}]}]}}}
        new = baseline.new_device_findings(snap, {"sections": {"lan_devices": {
            "ok": True, "scope": ["192.168.1.0/24"], "items": [{"address": "192.168.1.10", "mac": None}]}}}, "old")
        html = report_html.render(snap, new)
        table = html.split("Devices on your network", 1)[1].split("</table>", 1)[0]
        self.assertLess(table.index("192.168.1.2 "), table.index("192.168.1.10"))  # numeric order
        self.assertIn("3306/mysql (MySQL)", table)
        self.assertIn("none of the top 100", table)
        self.assertNotIn("<script>x", html)
        self.assertEqual(table.count(">new<"), 1)  # only .2 is new
        self.assertIn('192.168.1.2 <span class="chip sev-low">new</span>', table)

    def test_no_discovery_no_table(self):
        snap = {"collected_at": "x", "sections": {"host": {"ok": True, "items": [{"is_admin": True}]}}}
        self.assertNotIn("Devices on your network", report_html.render(snap, []))
