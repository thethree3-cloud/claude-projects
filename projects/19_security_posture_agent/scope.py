"""What --discover may scan: only your own local network, named explicitly.

This is the safety layer for the one part of the tool that sends packets to
other machines. A target is accepted only if ALL of these hold:

1. It's written as an IPv4 address or network (192.168.1.0/24, 192.168.1.20).
   Host names are refused: DNS could point a name anywhere.
2. It's private (10.x, 172.16-31.x, 192.168.x). Public internet addresses are
   never scanned, whatever the reason.
3. It's inside a network this PC is connected to right now (read from Windows,
   ignoring WSL/Hyper-V virtual adapters). A neighbor's or an employer's
   network you're not on can't be named.
4. It's no bigger than MAX_ADDRESSES addresses (a /22).

There's no default target: nothing is scanned unless you type one.
"""

import ipaddress
import re

import exposure

MAX_ADDRESSES = 1024
_PRIVATE = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")]
_SHAPE = re.compile(r"^\d{1,3}(\.\d{1,3}){3}(/\d{1,2})?$")


class ScopeError(ValueError):
    pass


def suggestion(interfaces):
    """What the user could pass, e.g. '192.168.1.0/24', or None."""
    nets = [n for n in exposure.lan_networks(interfaces) if _is_private(n)]
    return " ".join(str(n) for n in nets) or None


def _is_private(net):
    return any(net.subnet_of(p) for p in _PRIVATE)


def validate(targets, interfaces):
    """Return the accepted targets as IPv4Network objects, or raise ScopeError
    naming the first one refused and why."""
    if not targets:
        raise ScopeError("no target given; name your network, e.g. --discover 192.168.1.0/24")
    lan = [n for n in exposure.lan_networks(interfaces) if _is_private(n)]
    yours = ", ".join(str(n) for n in lan) or "none found"
    accepted = []
    for t in targets:
        text = str(t).strip()
        if not _SHAPE.match(text):
            raise ScopeError(f"{text!r}: use an IPv4 address or network like 192.168.1.0/24 (no names)")
        try:
            net = ipaddress.ip_network(text, strict=False)
        except ValueError as e:
            raise ScopeError(f"{text!r}: {e}") from None
        if net.num_addresses > MAX_ADDRESSES:
            raise ScopeError(f"{text}: {net.num_addresses} addresses is too many (limit {MAX_ADDRESSES}, a /22)")
        if not _is_private(net):
            raise ScopeError(f"{text}: not a private address; only your own local network can be scanned")
        if not any(net.subnet_of(n) for n in lan):
            raise ScopeError(f"{text}: not on a network this PC is connected to (yours: {yours})")
        if net not in accepted:
            accepted.append(net)
    return accepted
