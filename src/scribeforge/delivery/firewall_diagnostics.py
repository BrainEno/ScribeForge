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
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from scribeforge.utf8_stdio import utf8_subprocess_env

CommandRunner = Callable[[list[str], float], tuple[int, str, str]]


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

    def to_json_dict(self) -> dict[str, Any]:
        return {
            "platform": self.platform,
            "port": self.port,
            "checked": self.checked,
            "risk_level": self.risk_level,
            "active_profiles": list(self.active_profiles),
            "network_category": self.network_category,
            "inbound_rule_found": self.inbound_rule_found,
            "likely_blocked": self.likely_blocked,
            "summary_zh": self.summary_zh,
            "summary_en": self.summary_en,
            "troubleshooting_hints_zh": list(self.troubleshooting_hints_zh),
            "troubleshooting_hints_en": list(self.troubleshooting_hints_en),
            "allow_port_powershell_cmd": self.allow_port_powershell_cmd,
        }


def build_allow_port_powershell_command(port: int, *, rule_name: str | None = None) -> str:
    """Return a copyable PowerShell command allowing inbound TCP for ``port`` on Private/Public."""
    if port < 1 or port > 65535:
        raise ValueError(f"TCP port must be in 1..65535, got {port}")
    safe_name = rule_name or f"ScribeForge LAN Share TCP {port}"
    return (
        f'New-NetFirewallRule -DisplayName "{safe_name}" '
        f"-Direction Inbound -Action Allow -Protocol TCP -LocalPort {port} -Profile Private"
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
        )

    ps_cmd = build_allow_port_powershell_command(port)
    exec_runner = runner or _default_command_runner
    probe_script = (
        "$ErrorActionPreference='SilentlyContinue';"
        "$profiles=@(Get-NetFirewallProfile | Where-Object {$_.Enabled -eq $true} | Select-Object -ExpandProperty Name);"
        "$cats=@(Get-NetConnectionProfile | Select-Object -ExpandProperty NetworkCategory | ForEach-Object {$_.ToString()});"
        f"$rules=@(Get-NetFirewallPortFilter -Protocol TCP | Where-Object {{$_.LocalPort -eq '{port}' -or $_.LocalPort -eq 'Any'}} | "
        "Get-NetFirewallRule | Where-Object {$_.Enabled -eq 'True' -and $_.Direction -eq 'Inbound' -and $_.Action -eq 'Allow'});"
        "[pscustomobject]@{profiles=$profiles;categories=$cats;rule_count=$rules.Count} | ConvertTo-Json -Compress"
    )

    try:
        rc, stdout, _stderr = exec_runner(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", probe_script],
            timeout_seconds,
        )
    except (OSError, subprocess.SubprocessError):
        rc, stdout = 1, ""

    if rc != 0 or not stdout.strip():
        hints_zh = _base_lan_hints_zh() + [
            f"未能读取 Windows 防火墙状态；若手机扫码后连接超时，请以管理员身份运行下方命令临时放行端口 {port}。"
        ]
        hints_en = _base_lan_hints_en() + [
            f"Could not query Windows Firewall state; if phone connection times out, allow TCP port {port} via PowerShell."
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
        )

    try:
        parsed = json.loads(stdout.strip())
    except json.JSONDecodeError:
        parsed = {}

    raw_profiles = parsed.get("profiles") or []
    if isinstance(raw_profiles, str):
        raw_profiles = [raw_profiles]
    active_profiles = tuple(str(p) for p in raw_profiles if str(p).strip())

    raw_cats = parsed.get("categories") or []
    if isinstance(raw_cats, str):
        raw_cats = [raw_cats]
    categories = [str(c) for c in raw_cats if str(c).strip()]
    network_category = categories[0] if categories else "unknown"

    rule_count = int(parsed.get("rule_count") or 0)
    inbound_rule_found = rule_count > 0

    firewall_active = len(active_profiles) > 0
    is_public = any(c.lower() == "public" for c in categories)
    likely_blocked = firewall_active and not inbound_rule_found

    hints_zh = _base_lan_hints_zh()
    hints_en = _base_lan_hints_en()

    if not firewall_active:
        risk_level = "none"
        summary_zh = f"Windows 防火墙当前未启用，端口 {port} 预计可直连。"
        summary_en = f"Windows Firewall is disabled; TCP port {port} should be reachable."
    elif inbound_rule_found:
        risk_level = "low"
        summary_zh = f"已检测到端口 {port} 的入站放行规则（网络类型：{network_category}）。"
        summary_en = f"Inbound allow rule detected for port {port} (network: {network_category})."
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
        hints_zh.append(f"或以管理员身份运行 PowerShell 命令放行 TCP 端口 {port}。")
        hints_en.append(
            "Switch the active Wi-Fi profile from Public to Private in Windows Settings."
        )
        hints_en.append(f"Or run the PowerShell command as Administrator to allow TCP port {port}.")
    else:
        risk_level = "medium"
        summary_zh = (
            f"Windows 防火墙已启用（{', '.join(active_profiles)}），未检测到端口 {port} 专用入站规则；"
            "若手机扫码超时，请确认防火墙弹窗已放行或执行下方命令。"
        )
        summary_en = (
            f"Windows Firewall is active ({', '.join(active_profiles)}) with no explicit inbound "
            f"rule for port {port}; allow the port if mobile download times out."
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
    )
