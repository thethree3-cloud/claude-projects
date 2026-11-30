"""Which of this PC's listening ports can another device on the network reach?

Probing this PC from WSL doesn't answer that: WSL sits behind its own virtual
adapter and NAT, so it sees ports the Wi-Fi side blocks. Instead this works it
out from the inside, the way Windows Firewall does, from facts already in the
snapshot:

    listening port + the network type of each connection (Public/Private/Domain)
    + that profile's settings + the enabled inbound rules in force

Windows' order: firewall off for the profile -> reachable. Inbound rules
ignored ("Block all incoming") -> blocked. A matching block rule beats any
allow rule. Then a matching allow rule -> reachable. Otherwise the profile's
default (normally block).

It's an estimate, not a probe: it can't see a router or another firewall in the
way, and a rule this module can't parse is never treated as an allow. Only TCP
is judged. Pure functions, no I/O.
"""

import ipaddress
import re

# Connections Windows uses for its own virtual networks, not the real LAN.
_VIRTUAL_ADAPTER = re.compile(r"^(vethernet|loopback)", re.I)

# Remote-address keywords that cover the whole local network.
_LAN_WIDE = {"any", "localsubnet", "localsubnet4", "localsubnet6", "intranet", "intranetremoteaccess"}

_ENV = {
    "%systemroot%": "c:\\windows", "%windir%": "c:\\windows", "%systemdrive%": "c:",
    "%programfiles%": "c:\\program files", "%programfiles(x86)%": "c:\\program files (x86)",
    "%programdata%": "c:\\programdata",
}

DYNAMIC_RPC_START = 49152


def lan_interfaces(interfaces):
    """Real network connections: not WSL/Hyper-V virtual adapters, not link-local."""
    out = []
    for i in interfaces:
        addr = str(i.get("address") or "")
        if _VIRTUAL_ADAPTER.match(i.get("interface") or "") or addr.startswith("169.254."):
            continue
        if not i.get("category"):
            continue  # no network profile = not a connected network
        out.append(i)
    return out


def lan_networks(interfaces):
    """IPv4 networks of the real connections, e.g. [IPv4Network('192.168.1.0/24')]."""
    nets = []
    for i in lan_interfaces(interfaces):
        try:
            nets.append(ipaddress.ip_network(f"{i['address']}/{i['prefix']}", strict=False))
        except (ValueError, TypeError):
            continue
    return nets


def profile_of(category):
    """Network category -> firewall profile name."""
    c = (category or "").lower()
    return "domain" if c.startswith("domain") else c


def _expand(path):
    p = (path or "").strip().strip('"').lower()
    for var, value in _ENV.items():
        p = p.replace(var, value)
    return p


def _port_matches(specs, port):
    for s in specs:
        s = str(s).strip().lower()
        if s == "any":
            return True
        if s == "rpcepmap" and port == 135:
            return True
        if s == "rpc" and port >= DYNAMIC_RPC_START:
            return True
        if re.fullmatch(r"\d+-\d+", s):
            lo, hi = (int(x) for x in s.split("-"))
            if lo <= port <= hi:
                return True
        elif s.isdigit() and int(s) == port:
            return True
    return False


def _protocol_matches(protocol):
    return str(protocol).strip().lower() in ("any", "tcp", "6")


def _program_matches(rule_program, listener):
    rp = _expand(rule_program)
    if rp == "any":
        return True
    if rp == "system":
        return (listener.get("process") or "").lower() == "system"
    path = _expand(listener.get("process_path"))
    if path:
        return rp == path
    # Path hidden (non-admin): fall back to the program name.
    name = (listener.get("process") or "").lower()
    return bool(name) and rp.rsplit("\\", 1)[-1] in (name, name + ".exe")


def _service_matches(rule_service, listener, service_pids):
    s = (rule_service or "any").strip()
    if s.lower() == "any" or s == "*":
        return True
    pid = service_pids.get(s)
    if pid is None:
        # Case-insensitive retry; a service that isn't running opened no port.
        pid = next((v for k, v in service_pids.items() if k.lower() == s.lower()), None)
    return pid is not None and pid == listener.get("pid")


def _remote_scope(addresses, lan_nets):
    """'lan' = any device on the local network, 'some' = only listed addresses
    that are on it, None = nobody on the local network."""
    scope = None
    for a in addresses:
        a = str(a).strip()
        if a.lower() in _LAN_WIDE:
            return "lan"
        net = _parse_address(a)
        if net is not None and any(net.overlaps(n) for n in lan_nets):
            if any(n.subnet_of(net) for n in lan_nets):
                return "lan"
            scope = "some"
    return scope


def _parse_address(text):
    """'192.168.1.5', '192.168.1.0/24', '192.168.0.0/255.255.0.0', '10.0.0.1-10.0.0.9'."""
    try:
        if "-" in text:
            lo, hi = (ipaddress.ip_address(x) for x in text.split("-", 1))
            if lo.version != 4 or hi.version != 4:
                return None
            # Smallest network covering the range: an over-estimate of who can connect.
            return ipaddress.ip_network(f"{lo}/{_common_prefix(lo, hi)}", strict=False)
        net = ipaddress.ip_network(text, strict=False)
        return net if net.version == 4 else None
    except ValueError:
        return None


def _common_prefix(a, b):
    x = int(a) ^ int(b)
    return 32 - x.bit_length()


# Rules whose real limits PowerShell doesn't show. Checked live (admin dump, 2026-11-30):
# Get-NetFirewall*Filter reports "Any" port/interface for these, yet the Teredo rule's own
# description says "[TCP 2869]". Matching them as written made lsass, svchost and System
# look reachable on a Public network that blocks incoming connections.
_SPECIAL_INTERFACE = re.compile(r"wi-?fi ?direct|\bwfd|teredo", re.I)


def special_scope(rule):
    """Why a rule doesn't open this PC's regular network, or None if it might."""
    if rule.get("owner") or rule.get("package"):
        # An app-package (AppContainer) rule: it applies only to that one sandboxed app,
        # never to ordinary programs or services.
        return "app-package rule (applies to one sandboxed app only)"
    text = f"{rule.get('id') or ''} {rule.get('name') or ''}"
    if _SPECIAL_INTERFACE.search(text):
        return "limited to Wi-Fi Direct or Teredo connections"
    return None


def _rule_applies(rule, listener, profile, service_pids):
    return (
        rule["action"] in ("allow", "block")
        and not special_scope(rule)
        and ("any" in rule["profiles"] or profile in rule["profiles"])
        and _protocol_matches(rule["protocol"])
        and _port_matches(rule["local_ports"], listener["port"])
        and _program_matches(rule["program"], listener)
        and _service_matches(rule["service"], listener, service_pids)
    )


def _bound_to_lan(listener, lan_ips):
    a = str(listener.get("address") or "")
    return a in ("0.0.0.0", "::") or a in lan_ips


def assess(listener, rules, profiles, interfaces, service_pids=None):
    """Verdict for one listening TCP port:
        {"verdict": "reachable" | "blocked" | "not_on_lan",
         "profile": ..., "reason": ..., "rule": rule name or None, "from": "lan" | "some"}"""
    service_pids = service_pids or {}
    lan = lan_interfaces(interfaces)
    lan_ips = {str(i["address"]) for i in lan}
    if not _bound_to_lan(listener, lan_ips):
        return {"verdict": "not_on_lan", "reason": f"only listens on {listener.get('address')}"}
    lan_nets = lan_networks(interfaces)
    by_name = {p["profile"].lower(): p for p in profiles}

    blocked = None
    for profile in sorted({profile_of(i["category"]) for i in lan}):
        policy = by_name.get(profile)
        if policy is None:
            continue
        if not policy["enabled"]:
            return _reachable(profile, f"the firewall is off for the {profile.title()} profile", None, "lan")
        if not policy["inbound_rules_apply"]:
            blocked = blocked or _blocked(profile, "all incoming connections are blocked", None)
            continue
        matching = [r for r in rules if _rule_applies(r, listener, profile, service_pids)]
        block = next((r for r in matching if r["action"] == "block"
                      and _remote_scope(r["remote_addresses"], lan_nets) == "lan"), None)
        if block:
            blocked = blocked or _blocked(profile, "a block rule matches", block["name"])
            continue
        for r in matching:
            if r["action"] != "allow":
                continue
            scope = _remote_scope(r["remote_addresses"], lan_nets)
            if scope:
                return _reachable(profile, "an allow rule matches", r["name"], scope)
        if policy["default_inbound"] == "allow":
            return _reachable(profile, "the profile allows incoming connections by default", None, "lan")
        blocked = blocked or _blocked(profile, "no allow rule matches", None)
    return blocked or {"verdict": "blocked", "reason": "no connected network found", "rule": None}


def _reachable(profile, reason, rule, scope):
    return {"verdict": "reachable", "profile": profile, "reason": reason, "rule": rule, "from": scope}


def _blocked(profile, reason, rule):
    return {"verdict": "blocked", "profile": profile, "reason": reason, "rule": rule}
