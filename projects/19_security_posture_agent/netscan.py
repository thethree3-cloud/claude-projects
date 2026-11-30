"""Opt-in network discovery (--discover): which devices are on your network,
and which common services they offer. Wraps nmap, run from WSL.

What it does, and only this:
  1. Read Windows' neighbor (ARP) cache: devices this PC already talks to.
  2. nmap host discovery (-sn): a TCP connection attempt to a few common ports
     on each address in scope. Anything that answers is "up".
  3. nmap connect scan of the top 100 TCP ports on the devices that are up,
     with light service detection (-sV --version-light) to name what answers.

What it never does: no nmap scripts (-sC/--script), no OS fingerprinting, no
raw packets or root, no UDP, no logins or password guesses, no exploits. Every
argument is fixed here; the only variable part is the target list, which
scope.validate() already checked and which is re-parsed as IP addresses before
it reaches nmap. No shell is involved.

This PC is skipped: from WSL the probe goes through a virtual adapter and NAT,
so it would show ports the Wi-Fi side blocks. exposure.py judges this PC from
its firewall rules instead.
"""

import ipaddress
import subprocess
import xml.etree.ElementTree as ET

import collectors
import exposure

NMAP = "nmap"
TIMEOUT_S = 900
MAX_OUTPUT_BYTES = 20 * 1024 * 1024
MAX_HOSTS = 256

# Ports tried for "is anything at this address?": web, file sharing, remote
# login, printers, cameras, Apple/Android device services.
DISCOVERY_PORTS = "21,22,23,53,80,139,443,445,554,631,3389,5000,7000,8000,8080,8443,9100,62078"

_DISCOVERY_FLAGS = ["-sn", "-n", "-T3", "--max-retries", "1", f"-PS{DISCOVERY_PORTS}", "-oX", "-"]
_PORT_FLAGS = ["-sT", "-sV", "--version-light", "-Pn", "-T3", "--top-ports", "100",
               "--max-retries", "1", "--host-timeout", "120s", "-oX", "-"]

INSTALL_HINT = "nmap isn't installed. In your WSL/Ubuntu terminal run: sudo apt install nmap"


class NmapError(RuntimeError):
    pass


def _targets(items, networks=False):
    """Re-parse every target as an IP address/network: nothing else reaches argv."""
    parse = ipaddress.ip_network if networks else ipaddress.ip_address
    out = []
    for i in items:
        v = parse(str(i))
        if v.version != 4:
            raise ValueError(f"not IPv4: {i}")
        out.append(str(v))
    return out


def discovery_argv(networks):
    return [NMAP, *_DISCOVERY_FLAGS, *_targets(networks, networks=True)]


def ports_argv(hosts):
    return [NMAP, *_PORT_FLAGS, *_targets(hosts)]


def run_nmap(argv, timeout=TIMEOUT_S):
    """Run nmap with a fixed argv, no shell. Returns its XML text or raises NmapError."""
    try:
        proc = subprocess.run(argv, capture_output=True, stdin=subprocess.DEVNULL,
                              timeout=timeout, shell=False, check=False)
    except FileNotFoundError:
        raise NmapError(INSTALL_HINT) from None
    except subprocess.TimeoutExpired:
        raise NmapError(f"nmap timed out after {timeout}s") from None
    if len(proc.stdout) > MAX_OUTPUT_BYTES:
        raise NmapError(f"nmap output over {MAX_OUTPUT_BYTES} bytes, discarded")
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip().splitlines()
        raise NmapError(f"nmap failed: {err[0][:300] if err else f'exit {proc.returncode}'}")
    return proc.stdout.decode("utf-8", errors="replace")


def parse_xml(text):
    """nmap -oX output -> (nmap version, [host dicts]). Only hosts that are up
    and only open ports are kept. Device-supplied text (hostnames, product
    names) is untrusted and is treated as data everywhere downstream."""
    if "<!ENTITY" in text:
        raise NmapError("unexpected entity declaration in nmap output; refusing to parse")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        raise NmapError(f"could not parse nmap output: {e}") from None
    if root.tag != "nmaprun":
        raise NmapError("not nmap XML output")
    hosts = []
    for h in root.findall("host"):
        status = h.find("status")
        if status is None or status.get("state") != "up":
            continue
        addr = next((a.get("addr") for a in h.findall("address") if a.get("addrtype") == "ipv4"), None)
        if not addr:
            continue
        name = h.find("hostnames/hostname")
        ports = []
        for p in h.findall("ports/port"):
            state = p.find("state")
            if state is None or state.get("state") != "open":
                continue
            svc = p.find("service")
            svc = svc.attrib if svc is not None else {}
            ports.append({
                "port": int(p.get("portid")),
                "proto": p.get("protocol"),
                "service": svc.get("name"),
                "product": svc.get("product"),
                "version": svc.get("version"),
            })
        hosts.append({"address": addr, "hostname": name.get("name") if name is not None else None,
                      "open_ports": sorted(ports, key=lambda o: o["port"])})
    return root.get("version"), hosts


def _in_scope(address, networks):
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    return any(ip in n for n in networks) and not ip.is_multicast and \
        not any(ip == n.broadcast_address or ip == n.network_address for n in networks)


def discover(networks, interfaces, run=None, nmap=run_nmap, progress=print):
    """Scan the already-validated networks. Returns a snapshot section:
    {"ok", "error", "items": [device], "scope", "skipped_self", "engine"}."""
    import runner
    run = run or runner.run
    scope_text = [str(n) for n in networks]
    self_ips = {str(i["address"]) for i in exposure.lan_interfaces(interfaces)}

    neighbors = collectors.collect_net_neighbors(run)
    arp = {n["address"]: n.get("mac") for n in neighbors["items"] if _in_scope(n["address"], networks)}

    try:
        progress(f"  host discovery on {', '.join(scope_text)}...")
        version, up = parse_xml(nmap(discovery_argv(networks)))
        found = {h["address"]: ["answered"] for h in up}
        for a in arp:
            found.setdefault(a, []).append("in Windows' neighbor list")
        skipped = sorted(a for a in found if a in self_ips)
        live = sorted((a for a in found if a not in self_ips), key=ipaddress.ip_address)
        if len(live) > MAX_HOSTS:
            raise NmapError(f"{len(live)} devices answered (limit {MAX_HOSTS}); scan a smaller network")
        details = {}
        if live:
            progress(f"  checking the top 100 ports on {len(live)} device(s) (can take a few minutes)...")
            _, scanned = parse_xml(nmap(ports_argv(live)))
            details = {h["address"]: h for h in scanned}
    except NmapError as e:
        return {"ok": False, "error": str(e), "items": [], "scope": scope_text}

    items = []
    for a in live:
        d = details.get(a, {})
        items.append({"address": a, "hostname": d.get("hostname"), "mac": arp.get(a),
                      "found_by": found[a], "open_ports": d.get("open_ports", [])})
    section = {"ok": True, "error": None, "items": items, "scope": scope_text,
               "skipped_self": skipped, "engine": f"nmap {version}" if version else "nmap"}
    if not neighbors["ok"]:
        section["warning"] = f"Windows neighbor list unavailable: {neighbors['error']}"
    return section
