"""Cross-platform LAN network interface discovery and classification (#319).

Enumerates real host network interfaces across macOS, Linux, and Windows
without external dependencies, classifies Wi-Fi/Ethernet vs VPN/virtual vs
loopback addresses, and prevents 127.0.0.1 or VPN virtual tunnels from being
misreported as a phone-reachable LAN address.
"""

from __future__ import annotations

import ipaddress
import locale
import platform
import re
import socket
import subprocess
from dataclasses import dataclass
from typing import Any

_VPN_PREFIXES = (
    "utun",
    "tun",
    "tap",
    "wg",
    "tailscale",
    "ts",
    "zt",
    "ppp",
    "ipsec",
    "clash",
    "mihomo",
    "singbox",
    "sing-box",
    "feth",
)
_VIRTUAL_PREFIXES = (
    "docker",
    "br-",
    "veth",
    "virbr",
    "vmnet",
    "vboxnet",
    "awdl",
    "llw",
    "bridge",
    "ap",
    "anpi",
    "gif",
    "stf",
    "lo",
)
_VPN_KEYWORDS = (
    "vpn",
    "tailscale",
    "wireguard",
    "zerotier",
    "wintun",
    "tap-windows",
    "clash",
    "mihomo",
    "virtual",
    "hyper-v",
    "wsl",
    "vmware",
    "virtualbox",
    "docker",
    "vethernet",
)
_WIFI_KEYWORDS = ("wi-fi", "wifi", "wlan", "wireless", "airport", "无线")
_ETH_KEYWORDS = ("ethernet", "以太网", "eth", "enp", "eno", "ens")


@dataclass(frozen=True, slots=True)
class NetworkInterfaceCandidate:
    """One discovered local IP address bound to a host network interface."""

    name: str
    address: str
    family: str  # "ipv4" | "ipv6"
    kind: str  # "wifi" | "ethernet" | "lan" | "vpn" | "virtual" | "loopback" | "link_local"
    is_lan_reachable: bool
    is_loopback: bool
    is_vpn_or_virtual: bool
    is_default_route: bool = False

    def url_host(self) -> str:
        """Format the IP address for HTTP URLs (bracketed for IPv6)."""
        if self.family == "ipv6":
            return f"[{self.address}]"
        return self.address

    def to_json_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "address": self.address,
            "family": self.family,
            "kind": self.kind,
            "is_lan_reachable": self.is_lan_reachable,
            "is_loopback": self.is_loopback,
            "is_vpn_or_virtual": self.is_vpn_or_virtual,
            "is_default_route": self.is_default_route,
        }


def _strip_zone_id(address: str) -> str:
    return address.split("%", 1)[0].strip()


def _is_cgnat_vpn(ip_obj: ipaddress.IPv4Address) -> bool:
    # 100.64.0.0/10 (RFC 6598 Tailscale/CGNAT VPN) and 198.18.0.0/15 (Clash/Mihomo fake-IP TUN)
    return ip_obj in ipaddress.IPv4Network("100.64.0.0/10") or ip_obj in ipaddress.IPv4Network(
        "198.18.0.0/15"
    )


def classify_interface(
    name: str,
    raw_address: str,
    *,
    default_route_ip: str | None = None,
) -> NetworkInterfaceCandidate | None:
    """Classify an interface/address pair; return None for unusable addresses."""
    cleaned = _strip_zone_id(raw_address)
    if not cleaned:
        return None
    try:
        ip_obj = ipaddress.ip_address(cleaned)
    except ValueError:
        return None

    if ip_obj.is_unspecified or ip_obj.is_multicast:
        return None

    family = "ipv4" if isinstance(ip_obj, ipaddress.IPv4Address) else "ipv6"
    lowered = name.strip().lower()
    is_default = default_route_ip is not None and cleaned == default_route_ip

    if ip_obj.is_loopback or lowered in ("lo", "lo0", "loopback"):
        return NetworkInterfaceCandidate(
            name=name or "loopback",
            address=cleaned,
            family=family,
            kind="loopback",
            is_lan_reachable=False,
            is_loopback=True,
            is_vpn_or_virtual=False,
            is_default_route=False,
        )

    if ip_obj.is_link_local:
        return NetworkInterfaceCandidate(
            name=name or "link-local",
            address=cleaned,
            family=family,
            kind="link_local",
            is_lan_reachable=False,
            is_loopback=False,
            is_vpn_or_virtual=False,
            is_default_route=False,
        )

    is_vpn = (
        lowered.startswith(_VPN_PREFIXES)
        or any(kw in lowered for kw in _VPN_KEYWORDS)
        or (isinstance(ip_obj, ipaddress.IPv4Address) and _is_cgnat_vpn(ip_obj))
        or (isinstance(ip_obj, ipaddress.IPv6Address) and str(ip_obj).startswith("fd7a:115c:a1e0:"))
    )
    if is_vpn:
        return NetworkInterfaceCandidate(
            name=name or "vpn",
            address=cleaned,
            family=family,
            kind="vpn",
            is_lan_reachable=False,
            is_loopback=False,
            is_vpn_or_virtual=True,
            is_default_route=is_default,
        )

    if lowered.startswith(_VIRTUAL_PREFIXES):
        return NetworkInterfaceCandidate(
            name=name or "virtual",
            address=cleaned,
            family=family,
            kind="virtual",
            is_lan_reachable=False,
            is_loopback=False,
            is_vpn_or_virtual=True,
            is_default_route=is_default,
        )

    if any(kw in lowered for kw in _WIFI_KEYWORDS):
        kind = "wifi"
    elif any(kw in lowered for kw in _ETH_KEYWORDS):
        kind = "ethernet"
    else:
        kind = "lan"

    # Private LAN IPv4 (RFC 1918) or non-link-local IPv6 on a physical adapter
    lan_ok = bool(ip_obj.is_private or ip_obj.is_global)
    return NetworkInterfaceCandidate(
        name=name or "lan",
        address=cleaned,
        family=family,
        kind=kind,
        is_lan_reachable=lan_ok,
        is_loopback=False,
        is_vpn_or_virtual=False,
        is_default_route=is_default,
    )


def _probe_default_route_ipv4() -> str | None:
    """Non-transmitting UDP connect probe to identify the OS default route IP."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("192.0.2.1", 80))
        ip = str(sock.getsockname()[0])
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    finally:
        sock.close()
    return None


def _parse_unix_ifconfig(output: str) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    current_iface = ""
    is_up = True
    for line in output.splitlines():
        header = re.match(r"^([A-Za-z0-9_.:-]+):\s+flags=\d+<([^>]*)>", line)
        if header:
            current_iface = header.group(1)
            flags = header.group(2).split(",")
            is_up = "UP" in flags and "RUNNING" in flags
            continue
        if not current_iface or not is_up:
            continue
        inet4 = re.search(r"\binet\s+(\d+\.\d+\.\d+\.\d+)\b", line)
        if inet4:
            pairs.append((current_iface, inet4.group(1)))
            continue
        inet6 = re.search(r"\binet6\s+([0-9a-fA-F:]+(?:%[^\s]+)?)\b", line)
        if inet6:
            pairs.append((current_iface, inet6.group(1)))
    return pairs


def _parse_linux_ip_addr(output: str) -> list[tuple[str, str]]:
    """Parse both ``ip -o addr show`` (one-line) and multi-line ``ip addr show``."""
    pairs: list[tuple[str, str]] = []
    current_iface = ""
    for line in output.splitlines():
        stripped = line.strip()
        one_line = re.match(r"^\d+:\s+([^\s:]+)\s+inet6?\s+([^\s/]+)", stripped)
        if one_line:
            pairs.append((one_line.group(1), one_line.group(2)))
            continue
        header = re.match(r"^\d+:\s+([^\s:@]+)", stripped)
        if header:
            current_iface = header.group(1)
            continue
        if current_iface:
            addr_match = re.match(r"^inet6?\s+([^\s/]+)", stripped)
            if addr_match:
                pairs.append((current_iface, addr_match.group(1)))
    return pairs


def _decode_os_output(raw_bytes: bytes, *, preferred_encoding: str | None = None) -> str:
    """Decode subprocess stdout safely across UTF-8 Unix and localized Windows codepages."""
    pref = preferred_encoding or locale.getpreferredencoding(False) or "utf-8"
    encodings = ("utf-8", pref, "gbk")
    for enc in encodings:
        try:
            return raw_bytes.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    return raw_bytes.decode("utf-8", errors="replace")


def _parse_windows_ipconfig(output: str) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    current_iface = ""
    for line in output.splitlines():
        stripped_right = line.rstrip()
        if line and not line[0].isspace() and stripped_right.endswith((":", "：")):
            current_iface = stripped_right.rstrip(":：")
            continue
        if not current_iface:
            continue
        m4 = re.search(r"IPv4[^:：]*[:：]\s*([0-9]+\.[0-9]+\.[0-9]+\.[0-9]+)", line, re.IGNORECASE)
        if m4:
            pairs.append((current_iface, m4.group(1)))
            continue
        m6 = re.search(r"IPv6[^:：]*[:：]\s*([0-9a-fA-F:]+(?:%[^\s(]+)?)", line, re.IGNORECASE)
        if m6:
            pairs.append((current_iface, m6.group(1)))
    return pairs


def _collect_raw_os_interfaces(system_name: str | None = None) -> list[tuple[str, str]]:
    sys_name = (system_name or platform.system()).lower()
    raw: list[tuple[str, str]] = []
    commands: list[tuple[list[str], str]] = []
    if sys_name == "windows":
        commands.append((["ipconfig"], "ipconfig"))
    elif sys_name == "linux":
        commands.append((["ip", "-o", "addr", "show", "up"], "ip"))
        commands.append((["ifconfig"], "ifconfig"))
    else:
        commands.append((["ifconfig"], "ifconfig"))

    for cmd, parser_kind in commands:
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                timeout=3.0,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        if proc.returncode != 0 or not proc.stdout:
            continue
        decoded = _decode_os_output(proc.stdout)
        if parser_kind == "ipconfig":
            raw = _parse_windows_ipconfig(decoded)
        elif parser_kind == "ip":
            raw = _parse_linux_ip_addr(decoded)
        else:
            raw = _parse_unix_ifconfig(decoded)
        if raw:
            break

    # Supplement with socket.getaddrinfo(hostname) for environments where
    # neither ip nor ifconfig is present (e.g. minimal containers).
    if not raw:
        try:
            for info in socket.getaddrinfo(socket.gethostname(), None):
                addr = str(info[4][0])
                raw.append(("host", addr))
        except OSError:
            pass
    return raw


def _candidate_sort_key(item: NetworkInterfaceCandidate) -> tuple[int, int, int, int, str]:
    kind_rank = {
        "wifi": 0,
        "ethernet": 1,
        "lan": 2,
        "vpn": 3,
        "virtual": 4,
        "link_local": 5,
        "loopback": 6,
    }.get(item.kind, 7)
    return (
        0 if item.is_lan_reachable else 1,
        0 if item.family == "ipv4" else 1,
        0 if item.is_default_route else 1,
        kind_rank,
        item.address,
    )


def discover_network_interfaces(
    *,
    include_ipv6: bool = True,
    include_loopback: bool = True,
) -> list[NetworkInterfaceCandidate]:
    """Discover and rank local network interfaces for LAN wireless sharing."""
    default_ip = _probe_default_route_ipv4()
    raw_pairs = _collect_raw_os_interfaces()
    if default_ip and not any(addr == default_ip for _, addr in raw_pairs):
        raw_pairs.append(("default", default_ip))

    seen: set[str] = set()
    candidates: list[NetworkInterfaceCandidate] = []
    for name, raw_addr in raw_pairs:
        candidate = classify_interface(name, raw_addr, default_route_ip=default_ip)
        if candidate is None:
            continue
        if not include_ipv6 and candidate.family == "ipv6":
            continue
        if not include_loopback and candidate.is_loopback:
            continue
        if candidate.address in seen:
            continue
        seen.add(candidate.address)
        candidates.append(candidate)

    if include_loopback and "127.0.0.1" not in seen:
        candidates.append(
            NetworkInterfaceCandidate(
                name="loopback",
                address="127.0.0.1",
                family="ipv4",
                kind="loopback",
                is_lan_reachable=False,
                is_loopback=True,
                is_vpn_or_virtual=False,
                is_default_route=False,
            )
        )

    candidates.sort(key=_candidate_sort_key)
    return candidates


def select_advertised_interface(
    *,
    preferred_host: str | None = None,
    preferred_interface: str | None = None,
    candidates: list[NetworkInterfaceCandidate] | None = None,
) -> NetworkInterfaceCandidate:
    """Choose the best advertised host interface, never mislabeling 127.0.0.1 as LAN."""
    all_candidates = (
        candidates if candidates is not None else discover_network_interfaces(include_ipv6=True)
    )

    if preferred_host:
        cleaned = _strip_zone_id(preferred_host.strip("[]"))
        for item in all_candidates:
            if item.address == cleaned:
                return item
        classified = classify_interface("custom", cleaned)
        if classified is not None:
            return classified
        # Hostname provided explicitly by user
        return NetworkInterfaceCandidate(
            name="custom",
            address=cleaned,
            family="ipv4",
            kind="lan",
            is_lan_reachable=cleaned.lower() not in ("localhost", "127.0.0.1", "::1"),
            is_loopback=cleaned.lower() in ("localhost", "127.0.0.1", "::1"),
            is_vpn_or_virtual=False,
        )

    if preferred_interface:
        needle = preferred_interface.strip().lower()
        for item in all_candidates:
            if item.name.lower() == needle and item.family == "ipv4":
                return item
        for item in all_candidates:
            if item.name.lower() == needle:
                return item
        raise ValueError(f"Network interface not found: {preferred_interface}")

    # Default: pick the top LAN-reachable interface (preferring IPv4 physical NIC)
    for item in all_candidates:
        if item.is_lan_reachable and item.family == "ipv4":
            return item
    for item in all_candidates:
        if item.is_lan_reachable:
            return item
    # No LAN-reachable adapter found: fall back to loopback explicitly marked non-LAN
    for item in all_candidates:
        if item.is_loopback:
            return item
    return NetworkInterfaceCandidate(
        name="loopback",
        address="127.0.0.1",
        family="ipv4",
        kind="loopback",
        is_lan_reachable=False,
        is_loopback=True,
        is_vpn_or_virtual=False,
    )
