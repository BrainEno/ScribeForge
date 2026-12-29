"""Read-only Windows Firewall diagnostics for LAN wireless book transfer (issue #334).

When ``scribeforge share`` listens on an ephemeral high TCP port (e.g. 53419)
on Windows, Windows Defender Firewall on a Public or Private network profile
may silently drop inbound connections from phones on the same Wi-Fi.

This module performs strictly READ-ONLY inspection (never elevating privileges
or modifying OS rules) and produces actionable troubleshooting steps plus a
copyable PowerShell command if the user chooses to allow the port.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from scribeforge.utf8_stdio import utf8_subprocess_env

CommandRunner = Callable[[list[str], float], tuple[int, str, str]]

_VALID_PROFILES = frozenset({"Private", "Public", "Domain", "Any"})


@dataclass(frozen=True, slots=True)
class FirewallDiagnosticReport:
    """Read-only firewall & connectivity diagnostic summary for a LAN share port."""

    platform: str
    port: int
    checked: bool
    risk_level: str  # "none", "low", "medium", "high", "unknown"
    active_profiles: tuple[str, ...]
    network_category: str  # "Private", "Public", "DomainAuthenticated", "unknown"
    inbound_rule_found: bool | None
    likely_blocked: bool
    summary_zh: str
    summary_en: str
    troubleshooting_hints_zh: tuple[str, ...]
    troubleshooting_hints_en: tuple[str, ...]
    allow_port_powershell_cmd: str | None = None
    explicit_block_rule_found: bool = False

    def to_json_dict(self) -> dict[str, Any]:
        return {
            "platform": self.platform,
            "port": self.port,
            "checked": self.checked,
            "risk_level": self.risk_level,
            "active_profiles": list(self.active_profiles),
            "network_category": self.network_category,
            "inbound_rule_found": self.inbound_rule_found,
            "explicit_block_rule_found": self.explicit_block_rule_found,
            "likely_blocked": self.likely_blocked,
            "summary_zh": self.summary_zh,
            "summary_en": self.summary_en,
            "troubleshooting_hints_zh": list(self.troubleshooting_hints_zh),
            "troubleshooting_hints_en": list(self.troubleshooting_hints_en),
            "allow_port_powershell_cmd": self.allow_port_powershell_cmd,
        }


def build_allow_port_powershell_command(
    port: int,
    *,
    profile: str = "Private",
    rule_name: str | None = None,
) -> str:
    """Return a copyable PowerShell command allowing inbound TCP for ``port`` on ``profile``.

    By default targets the ``Private`` network profile so home/office Wi-Fi is
    permitted without exposing the port on untrusted ``Public`` networks.
    """
    if port < 1 or port > 65535:
        raise ValueError(f"TCP port must be in 1..65535, got {port}")
    normalized_profile = profile.strip()
    if normalized_profile not in _VALID_PROFILES:
        raise ValueError(
            f"Firewall profile must be one of {sorted(_VALID_PROFILES)}, got {profile!r}"
        )
    safe_name = rule_name or f"ScribeForge LAN Share TCP {port}"
    return (
        f'New-NetFirewallRule -DisplayName "{safe_name}" '
        f"-Direction Inbound -Action Allow -Protocol TCP -LocalPort {port} "
        f"-Profile {normalized_profile}"
    )


def _default_command_runner(cmd: list[str], timeout_seconds: float) -> tuple[int, str, str]:
    completed = subprocess.run(
        cmd,
        capture_output=True,
        timeout=timeout_seconds,
        check=False,
        env=utf8_subprocess_env(),
    )
    stdout = completed.stdout.decode("utf-8", errors="replace")
    stderr = completed.stderr.decode("utf-8", errors="replace")
    return completed.returncode, stdout, stderr


def _base_lan_hints_zh() -> list[str]:
    return [
        "确认手机与电脑连接在同一个局域网 Wi-Fi（未开启路由器 AP 隔离或访客网络）。",
        "如电脑或手机开启了 VPN / 代理软件，请临时关闭或开启局域网直连（Allow LAN）。",
    ]


def _base_lan_hints_en() -> list[str]:
    return [
        "Confirm both phone and computer are on the same Wi-Fi LAN (not guest Wi-Fi / AP isolation).",
        "Temporarily pause VPN/proxy tools or enable LAN bypass on both devices.",
    ]


def _normalize_network_profile(category: str) -> str:
    lowered = category.strip().lower()
    if lowered in ("domain", "domainauthenticated"):
        return "Domain"
    if lowered == "private":
        return "Private"
    if lowered == "public":
        return "Public"
    return "unknown"


def _is_rule_enabled(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value == 1
    return str(value).strip().lower() in ("true", "1", "yes", "enabled")


def _is_inbound_direction(value: Any) -> bool:
    if isinstance(value, int):
        return value == 1
    return str(value).strip().lower() == "inbound"


def _is_tcp_protocol(value: Any) -> bool:
    if isinstance(value, int):
        return value == 6
    text = str(value).strip().lower()
    return text in ("tcp", "any", "6")


def _normalize_action(value: Any) -> str:
    if isinstance(value, int):
        if value == 2:
            return "allow"
        if value == 4:
            return "block"
    return str(value).strip().lower()


def port_spec_matches(local_port: Any, port: int) -> bool:
    """Return True if a Windows Firewall LocalPort spec covers ``port``.

    Supports exact integer/string ports, ``"Any"``, port ranges ``"50000-60000"``,
    comma-separated lists, and list/tuple values returned by PowerShell.
    Rejects unrelated symbolic filters such as ``"RPC"`` or ``"RPCEPMAP"``.
    """
    if local_port is None:
        return False
    tokens: list[str] = []
    if isinstance(local_port, (list, tuple)):
        for item in local_port:
            tokens.extend(str(item).split(","))
    else:
        tokens.extend(str(local_port).split(","))

    for raw in tokens:
        token = raw.strip()
        if not token:
            continue
        if token.lower() == "any":
            return True
        if "-" in token:
            parts = token.split("-", 1)
            if len(parts) == 2 and parts[0].strip().isdigit() and parts[1].strip().isdigit():
                lo = int(parts[0].strip())
                hi = int(parts[1].strip())
                if 1 <= lo <= port <= hi <= 65535:
                    return True
            continue
        if token.isdigit() and int(token) == port:
            return True
    return False


def profile_spec_matches(rule_profile: Any, target_profile: str) -> bool:
    """Return True if a rule's Profile applies to ``target_profile``."""
    if target_profile == "unknown":
        return True
    if rule_profile is None:
        return False
    tokens: list[str] = []
    if isinstance(rule_profile, (list, tuple)):
        for item in rule_profile:
            tokens.extend(str(item).split(","))
    else:
        tokens.extend(str(rule_profile).split(","))

    target_lower = target_profile.lower()
    for raw in tokens:
        tok = raw.strip().lower()
        if not tok:
            continue
        if tok == "any":
            return True
        if tok == target_lower:
            return True
        if tok == "domain" and target_lower == "domainauthenticated":
            return True
    return False


def evaluate_firewall_rules_for_port(
    rules: Iterable[dict[str, Any]],
    port: int,
    *,
    target_profile: str = "unknown",
) -> tuple[bool, bool]:
    """Evaluate structured Windows Firewall rules for inbound TCP ``port``.

    Returns ``(allow_matched, block_matched)``. Only enabled Inbound TCP/Any
    rules matching both ``port`` and ``target_profile`` are counted.
    """
    allow_matched = False
    block_matched = False
    for rule in rules:
        if not isinstance(rule, dict):
            continue
        if not _is_rule_enabled(rule.get("Enabled")):
            continue
        if not _is_inbound_direction(rule.get("Direction")):
            continue
        if not _is_tcp_protocol(rule.get("Protocol", "TCP")):
            continue
        if not port_spec_matches(rule.get("LocalPort"), port):
            continue
        if not profile_spec_matches(rule.get("Profile", "Any"), target_profile):
            continue
        action = _normalize_action(rule.get("Action"))
        if action == "block":
            block_matched = True
        elif action == "allow":
            allow_matched = True
    return allow_matched, block_matched


def _unknown_windows_report(port: int, ps_cmd: str, *, reason: str) -> FirewallDiagnosticReport:
    hints_zh = _base_lan_hints_zh() + [
        f"未能读取 Windows 防火墙状态（{reason}）；若手机扫码后连接超时，请以管理员身份运行下方命令临时放行端口 {port}。"
    ]
    hints_en = _base_lan_hints_en() + [
        f"Could not query Windows Firewall state ({reason}); if phone connection times out, allow TCP port {port} via PowerShell."
    ]
    return FirewallDiagnosticReport(
        platform="windows",
        port=port,
        checked=False,
        risk_level="unknown",
        active_profiles=(),
        network_category="unknown",
        inbound_rule_found=None,
        likely_blocked=False,
        summary_zh="未能自动检测 Windows 防火墙状态（已安全跳过，不影响服务启动）。",
        summary_en="Could not inspect Windows Firewall state (skipped safely).",
        troubleshooting_hints_zh=tuple(hints_zh),
        troubleshooting_hints_en=tuple(hints_en),
        allow_port_powershell_cmd=ps_cmd,
        explicit_block_rule_found=False,
    )


def inspect_windows_firewall_for_port(
    port: int,
    *,
    platform_name: str | None = None,
    runner: CommandRunner | None = None,
    timeout_seconds: float = 3.0,
) -> FirewallDiagnosticReport:
    """Perform a safe, read-only Windows Firewall check for an inbound LAN TCP port."""
    if port < 1 or port > 65535:
        raise ValueError(f"TCP port must be in 1..65535, got {port}")
    plat = (platform_name or sys.platform).lower()
    if not plat.startswith("win"):
        return FirewallDiagnosticReport(
            platform=plat,
            port=port,
            checked=False,
            risk_level="low",
            active_profiles=(),
            network_category="unknown",
            inbound_rule_found=None,
            likely_blocked=False,
            summary_zh="非 Windows 平台，无需检查 Windows 防火墙规则。",
            summary_en="Non-Windows host; Windows Firewall check skipped.",
            troubleshooting_hints_zh=tuple(_base_lan_hints_zh()),
            troubleshooting_hints_en=tuple(_base_lan_hints_en()),
            allow_port_powershell_cmd=None,
            explicit_block_rule_found=False,
        )

    ps_cmd = build_allow_port_powershell_command(port, profile="Private")
    exec_runner = runner or _default_command_runner
    probe_script = (
        "$ErrorActionPreference='SilentlyContinue';"
        "$profiles=@(Get-NetFirewallProfile | Where-Object {$_.Enabled -eq $true} | Select-Object -ExpandProperty Name);"
        "$cats=@(Get-NetConnectionProfile | Select-Object -ExpandProperty NetworkCategory | ForEach-Object {$_.ToString()});"
        "$rules=@();"
        "$filters=Get-NetFirewallPortFilter -Protocol TCP;"
        "foreach($f in $filters){"
        "$lp=$f.LocalPort;"
        "if($null -eq $lp){continue};"
        "$r=Get-NetFirewallRule -AssociatedNetFirewallPortFilter $f;"
        "foreach($item in $r){"
        "if($item.Direction -ne 'Inbound'){continue};"
        "$rules+=[pscustomobject]@{"
        "Name=$item.DisplayName;Enabled=$item.Enabled.ToString();"
        "Direction=$item.Direction.ToString();Action=$item.Action.ToString();"
        "Profile=$item.Profile.ToString();Protocol=$f.Protocol.ToString();"
        "LocalPort=$lp}}};"
        "[pscustomobject]@{profiles=$profiles;categories=$cats;rules=$rules} | ConvertTo-Json -Depth 4 -Compress"
    )

    try:
        rc, stdout, stderr = exec_runner(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", probe_script],
            timeout_seconds,
        )
    except subprocess.TimeoutExpired:
        return _unknown_windows_report(port, ps_cmd, reason="PowerShell timeout")
    except (OSError, subprocess.SubprocessError) as exc:
        return _unknown_windows_report(port, ps_cmd, reason=str(exc) or "subprocess error")

    if rc != 0 or not stdout.strip():
        detail = stderr.strip().splitlines()[0] if stderr and stderr.strip() else f"exit={rc}"
        return _unknown_windows_report(port, ps_cmd, reason=detail)

    try:
        parsed = json.loads(stdout.strip())
    except json.JSONDecodeError:
        return _unknown_windows_report(port, ps_cmd, reason="invalid JSON output")

    if not isinstance(parsed, dict):
        return _unknown_windows_report(port, ps_cmd, reason="unexpected JSON payload")

    raw_profiles = parsed.get("profiles") or []
    if isinstance(raw_profiles, str):
        raw_profiles = [raw_profiles]
    if not isinstance(raw_profiles, list):
        return _unknown_windows_report(port, ps_cmd, reason="invalid profiles field")
    active_profiles = tuple(str(p) for p in raw_profiles if str(p).strip())

    raw_cats = parsed.get("categories") or []
    if isinstance(raw_cats, str):
        raw_cats = [raw_cats]
    if not isinstance(raw_cats, list):
        return _unknown_windows_report(port, ps_cmd, reason="invalid categories field")
    categories = [str(c) for c in raw_cats if str(c).strip()]
    network_category = categories[0] if categories else "unknown"
    normalized_cat = _normalize_network_profile(network_category)

    # Check whether the firewall is enabled specifically on the active network profile
    active_profile_set = {p.lower() for p in active_profiles}
    if normalized_cat != "unknown":
        firewall_active_for_network = normalized_cat.lower() in active_profile_set
    else:
        firewall_active_for_network = len(active_profiles) > 0

    explicit_block = False
    if "rules" in parsed:
        raw_rules = parsed.get("rules")
        if raw_rules is None:
            rule_list: list[dict[str, Any]] = []
        elif isinstance(raw_rules, dict):
            rule_list = [raw_rules]
        elif isinstance(raw_rules, list):
            rule_list = [r for r in raw_rules if isinstance(r, dict)]
        else:
            return _unknown_windows_report(port, ps_cmd, reason="invalid rules field")
        allow_matched, explicit_block = evaluate_firewall_rules_for_port(
            rule_list, port, target_profile=normalized_cat
        )
        inbound_rule_found = allow_matched and not explicit_block
    elif "rule_count" in parsed:
        try:
            rule_count = int(parsed.get("rule_count") or 0)
        except (TypeError, ValueError):
            return _unknown_windows_report(port, ps_cmd, reason="invalid rule_count field")
        inbound_rule_found = rule_count > 0
    else:
        return _unknown_windows_report(port, ps_cmd, reason="missing rules/rule_count field")

    is_public = normalized_cat == "Public"
    if is_public:
        ps_cmd = build_allow_port_powershell_command(port, profile="Public")
    elif normalized_cat == "Domain":
        ps_cmd = build_allow_port_powershell_command(port, profile="Domain")

    likely_blocked = firewall_active_for_network and (explicit_block or not inbound_rule_found)

    hints_zh = _base_lan_hints_zh()
    hints_en = _base_lan_hints_en()

    if not firewall_active_for_network:
        risk_level = "none"
        summary_zh = (
            f"Windows 防火墙在当前网络配置档（{network_category}）未启用，端口 {port} 预计可直连。"
        )
        summary_en = (
            f"Windows Firewall is disabled for the active profile ({network_category}); "
            f"TCP port {port} should be reachable."
        )
    elif explicit_block:
        risk_level = "high"
        summary_zh = (
            f"检测到针对 TCP 端口 {port} 的启用入站拦截（Block）规则（网络类型：{network_category}），"
            "Block 规则优先级高于 Allow，手机扫码将被防火墙拒绝。"
        )
        summary_en = (
            f"An enabled inbound Block rule matches TCP port {port} (profile: {network_category}); "
            "Block rules override Allow rules and will reject phone connections."
        )
        hints_zh.append(
            "请在「高级安全 Windows Defender 防火墙 -> 入站规则」中检查并禁用冲突的阻止规则。"
        )
        hints_en.append(
            "Inspect Windows Defender Firewall with Advanced Security -> Inbound Rules and disable the conflicting Block rule."
        )
    elif inbound_rule_found:
        risk_level = "low"
        summary_zh = f"已检测到端口 {port} 的有效入站放行规则（网络类型：{network_category}）。"
        summary_en = (
            f"Valid inbound allow rule detected for port {port} (network: {network_category})."
        )
    elif is_public:
        risk_level = "high"
        summary_zh = (
            f"当前网络为「公用网络（Public）」且未检测到端口 {port} 的入站放行规则，"
            "手机扫码后极可能被 Windows 防火墙拦截。"
        )
        summary_en = (
            f"Network profile is Public and no inbound allow rule was found for port {port}; "
            "Windows Firewall will likely block phone connections."
        )
        hints_zh.append("建议在 Windows 设置中将当前 Wi-Fi 切换为「专用网络（Private）」。")
        hints_zh.append(f"或以管理员身份运行下方 PowerShell 命令临时放行 TCP 端口 {port}。")
        hints_en.append(
            "Switch the active Wi-Fi profile from Public to Private in Windows Settings."
        )
        hints_en.append(f"Or run the PowerShell command as Administrator to allow TCP port {port}.")
    else:
        risk_level = "medium"
        summary_zh = (
            f"Windows 防火墙已启用（{', '.join(active_profiles)}，当前网络：{network_category}），"
            f"未检测到端口 {port} 的专用入站放行规则；若手机扫码超时，请确认防火墙弹窗已放行或执行下方命令。"
        )
        summary_en = (
            f"Windows Firewall is active ({', '.join(active_profiles)}, network: {network_category}) "
            f"with no explicit inbound allow rule for port {port}; allow the port if mobile download times out."
        )
        hints_zh.append(f"若扫码后浏览器超时，可复制下方 PowerShell 命令放行 TCP 端口 {port}。")
        hints_en.append(
            f"If mobile download times out, run the PowerShell command to allow port {port}."
        )

    return FirewallDiagnosticReport(
        platform="windows",
        port=port,
        checked=True,
        risk_level=risk_level,
        active_profiles=active_profiles,
        network_category=network_category,
        inbound_rule_found=inbound_rule_found,
        likely_blocked=likely_blocked,
        summary_zh=summary_zh,
        summary_en=summary_en,
        troubleshooting_hints_zh=tuple(hints_zh),
        troubleshooting_hints_en=tuple(hints_en),
        allow_port_powershell_cmd=ps_cmd,
        explicit_block_rule_found=explicit_block,
    )
