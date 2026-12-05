"""SSRF protection: only connect to public IP addresses.

The guard resolves the host *once*, validates every resolved address and then
connects to one of those exact addresses. Because validation and connection use
the same resolution, DNS rebinding between "check" and "use" is not possible.
"""

from __future__ import annotations

import ipaddress
import socket
import time
from typing import Callable, List, Optional, Tuple, Union

IPAddress = Union[ipaddress.IPv4Address, ipaddress.IPv6Address]

# Ranges that ``is_global`` does not cover on every supported Python version.
_EXTRA_BLOCKED = [
    ipaddress.ip_network(n)
    for n in (
        "0.0.0.0/8",
        "100.64.0.0/10",  # carrier-grade NAT
        "192.0.0.0/24",
        "198.18.0.0/15",  # benchmarking
        "224.0.0.0/4",
        "240.0.0.0/4",
        "64:ff9b:1::/48",
        "fc00::/7",
        "fe80::/10",
        "fec0::/10",  # deprecated site-local; still routed internally on some networks
        "ff00::/8",
    )
]
_MAX_ATTEMPTS = 6  # addresses tried per connection
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_BLOCKED_NAMES = ("localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback")
_BLOCKED_SUFFIXES = (".localhost", ".local", ".internal", ".home.arpa")


class BlockedAddressError(Exception):
    """Raised when a URL would reach a private, loopback, link-local or metadata address."""


def embedded_ipv4(ip: IPAddress) -> Optional[ipaddress.IPv4Address]:
    """Return an IPv4 address tunnelled inside an IPv6 address, if any."""
    if not isinstance(ip, ipaddress.IPv6Address):
        return None
    if ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    if ip.sixtofour is not None:
        return ip.sixtofour
    if ip.teredo is not None:
        return ip.teredo[1]
    if ip in _NAT64:
        return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    if int(ip) >> 32 == 0 and int(ip) > 1:  # deprecated IPv4-compatible ::a.b.c.d
        return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    return None


def is_public_ip(ip: IPAddress) -> bool:
    """True only for globally routable unicast addresses."""
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        # ::ffff:a.b.c.d reaches a.b.c.d itself; Python 3.9-3.12 call the whole mapped range private
        return is_public_ip(ip.ipv4_mapped)
    inner = embedded_ipv4(ip)
    if inner is not None and not is_public_ip(inner):
        return False
    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or not ip.is_global
    ):
        return False
    return not any(ip.version == net.version and ip in net for net in _EXTRA_BLOCKED)


def check_hostname(host: str) -> None:
    """Cheap name-based checks before DNS (the IP check is the real gate)."""
    h = host.lower().rstrip(".")
    if not h:
        raise BlockedAddressError("empty host")
    if h in _BLOCKED_NAMES or h.endswith(_BLOCKED_SUFFIXES):
        raise BlockedAddressError(f"host '{host}' is a local name")


class NetGuard:
    """Resolves and validates addresses; provides a ``create_connection`` replacement."""

    def __init__(self, allow_private: bool = False, resolver: Optional[Callable[..., List[Tuple]]] = None) -> None:
        self.allow_private = allow_private
        # getaddrinfo-compatible; tests pass a fake one so the real policy runs without DNS.
        self._getaddrinfo = resolver or socket.getaddrinfo

    def resolve(self, host: str, port: int) -> List[Tuple[int, Tuple]]:
        """Resolve *host* and return ``(family, sockaddr)`` pairs that are allowed."""
        if not self.allow_private:
            check_hostname(host)
        try:
            infos = self._getaddrinfo(host, port, 0, socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise OSError(f"cannot resolve host '{host}': {exc.strerror or exc}") from None
        allowed: List[Tuple[int, Tuple]] = []
        for family, _type, _proto, _canon, sockaddr in infos:
            raw = sockaddr[0].split("%", 1)[0]
            try:
                ip = ipaddress.ip_address(raw)
            except ValueError:
                continue
            if not self.allow_private and not is_public_ip(ip):
                # One bad address poisons the whole name: refuse rather than pick another.
                raise BlockedAddressError(
                    f"host '{host}' resolves to non-public address {ip} "
                    "(set FRESH_WEB_ALLOW_PRIVATE=1 to allow)"
                )
            allowed.append((family, sockaddr))
        if not allowed:
            raise OSError(f"no usable address for host '{host}'")
        return allowed

    def create_connection(
        self,
        address: Tuple[str, int],
        timeout: Optional[float] = None,
        source_address: Optional[Tuple[str, int]] = None,
    ) -> socket.socket:
        """Drop-in for :func:`socket.create_connection` that only dials validated IPs."""
        host, port = address
        last_error: Optional[OSError] = None
        # *timeout* bounds the whole call, not each address: a name with 20 dead addresses
        # must not turn a 5 s timeout into 100 s. Each attempt gets a fair share of what is
        # left (at least ~1.5 s when available), and at most _MAX_ATTEMPTS addresses are tried.
        candidates = self.resolve(host, port)[:_MAX_ATTEMPTS]
        deadline = None if timeout is None else time.monotonic() + timeout
        for index, (family, sockaddr) in enumerate(candidates):
            attempt_timeout: Optional[float] = None
            if deadline is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                share = remaining / (len(candidates) - index)
                attempt_timeout = max(share, min(remaining, 1.5))
            sock = socket.socket(family, socket.SOCK_STREAM)
            try:
                if attempt_timeout is not None:
                    sock.settimeout(attempt_timeout)
                if source_address:
                    sock.bind(source_address)
                self._connect(sock, sockaddr)
                if timeout is not None:
                    sock.settimeout(timeout)  # callers expect their own timeout for I/O
                return sock
            except OSError as exc:
                last_error = exc
                sock.close()
        if deadline is not None and time.monotonic() >= deadline:
            raise socket.timeout(f"timed out connecting to {host}:{port}")
        raise last_error or OSError(f"could not connect to {host}:{port}")

    def _connect(self, sock: socket.socket, sockaddr: Tuple) -> None:
        """Dial the validated address (a seam for tests, which redirect it to a local server)."""
        sock.connect(sockaddr)
