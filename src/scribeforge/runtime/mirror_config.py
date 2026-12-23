"""PyPI and model-hub mirror presets, validation, and offline bundle inspection.

Desktop users in mainland China frequently encounter multi-minute timeouts or
TLS resets when installing Python wheels (PyTorch, PaddleOCR, MinerU) and
downloading OCR weights from default international endpoints. This module
provides curated, auditable mirror presets, URL validation, probe ranking,
and offline model bundle verification.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


@dataclass(frozen=True, slots=True)
class MirrorPreset:
    """One named mirror configuration for Python wheels and model weights."""

    preset_id: str
    display_name_zh: str
    display_name_en: str
    region: str
    pypi_index_url: str
    pypi_trusted_host: str
    hf_endpoint: str
    modelscope_enabled: bool = False
    description_zh: str = ""
    description_en: str = ""

    def pip_args(self) -> tuple[str, ...]:
        """Return pip CLI flags for this mirror."""

        args = ["-i", self.pypi_index_url]
        if self.pypi_trusted_host:
            args.extend(["--trusted-host", self.pypi_trusted_host])
        return tuple(args)

    def environment_overrides(self) -> dict[str, str]:
        """Return environment variables enforcing this mirror for pip & HF."""

        env: dict[str, str] = {
            "PIP_INDEX_URL": self.pypi_index_url,
            "HF_ENDPOINT": self.hf_endpoint,
            "HF_HUB_DISABLE_TELEMETRY": "1",
        }
        if self.pypi_trusted_host:
            env["PIP_TRUSTED_HOST"] = self.pypi_trusted_host
        if self.modelscope_enabled:
            env["SCRIBEFORGE_MODEL_SOURCE"] = "modelscope"
        else:
            env["SCRIBEFORGE_MODEL_SOURCE"] = "huggingface"
        return env

    def to_dict(self) -> dict[str, Any]:
        return {
            "preset_id": self.preset_id,
            "display_name_zh": self.display_name_zh,
            "display_name_en": self.display_name_en,
            "region": self.region,
            "pypi_index_url": self.pypi_index_url,
            "pypi_trusted_host": self.pypi_trusted_host,
            "hf_endpoint": self.hf_endpoint,
            "modelscope_enabled": self.modelscope_enabled,
            "description_zh": self.description_zh,
            "description_en": self.description_en,
        }


BUILTIN_MIRROR_PRESETS: tuple[MirrorPreset, ...] = (
    MirrorPreset(
        preset_id="tsinghua",
        display_name_zh="清华大学 TUNA 镜像（推荐国内用户）",
        display_name_en="Tsinghua TUNA Mirror (Recommended in China)",
        region="CN",
        pypi_index_url="https://pypi.tuna.tsinghua.edu.cn/simple",
        pypi_trusted_host="pypi.tuna.tsinghua.edu.cn",
        hf_endpoint="https://hf-mirror.com",
        modelscope_enabled=True,
        description_zh="教育网与公网均具备高带宽，显著加速 PyTorch / Paddle / MinerU 依赖与模型下载。",
        description_en="High-throughput mainland China mirror for PyPI wheels and model weights.",
    ),
    MirrorPreset(
        preset_id="aliyun",
        display_name_zh="阿里云镜像",
        display_name_en="Alibaba Cloud Mirror",
        region="CN",
        pypi_index_url="https://mirrors.aliyun.com/pypi/simple/",
        pypi_trusted_host="mirrors.aliyun.com",
        hf_endpoint="https://hf-mirror.com",
        modelscope_enabled=True,
        description_zh="电信/联通/移动多线 CDN 加速，适合家庭宽带与企业网络。",
        description_en="Multi-carrier CDN mirror suitable for consumer and enterprise networks in China.",
    ),
    MirrorPreset(
        preset_id="huawei",
        display_name_zh="华为云镜像",
        display_name_en="Huawei Cloud Mirror",
        region="CN",
        pypi_index_url="https://repo.huaweicloud.com/repository/pypi/simple",
        pypi_trusted_host="repo.huaweicloud.com",
        hf_endpoint="https://hf-mirror.com",
        modelscope_enabled=True,
        description_zh="稳定的国内云镜像备选，适合校园或政企内网回退。",
        description_en="Reliable fallback mirror in China for corporate and campus networks.",
    ),
    MirrorPreset(
        preset_id="official",
        display_name_zh="官方源（PyPI + HuggingFace）",
        display_name_en="Official Upstream (PyPI + HuggingFace)",
        region="GLOBAL",
        pypi_index_url="https://pypi.org/simple",
        pypi_trusted_host="pypi.org",
        hf_endpoint="https://huggingface.co",
        modelscope_enabled=False,
        description_zh="直接连接官方上游仓库，适合海外网络或已配置代理的环境。",
        description_en="Direct connection to official PyPI and HuggingFace repositories.",
    ),
)

_PRESETS_BY_ID: dict[str, MirrorPreset] = {p.preset_id: p for p in BUILTIN_MIRROR_PRESETS}


def get_mirror_preset(preset_id: str) -> MirrorPreset:
    """Look up a built-in mirror preset by ID."""

    key = preset_id.strip().lower()
    if key not in _PRESETS_BY_ID:
        available = ", ".join(sorted(_PRESETS_BY_ID))
        raise ValueError(f"Unknown mirror preset '{preset_id}'. Available: {available}")
    return _PRESETS_BY_ID[key]


def validate_mirror_url(url: str, *, allow_http: bool = False) -> str:
    """Validate a custom PyPI or HuggingFace mirror URL.

    Rejects embedded credentials, missing hosts, and non-HTTP(S) schemes.
    """

    cleaned = url.strip()
    if not cleaned:
        raise ValueError("Mirror URL cannot be empty")
    parsed = urlparse(cleaned)
    allowed_schemes = ("https", "http") if allow_http else ("https",)
    if parsed.scheme not in allowed_schemes:
        raise ValueError(f"Mirror URL must use {' or '.join(allowed_schemes)}: {cleaned}")
    if not parsed.hostname:
        raise ValueError(f"Mirror URL is missing a hostname: {cleaned}")
    if parsed.username or parsed.password:
        raise ValueError("Mirror URL must not embed credentials")
    return cleaned


def build_custom_mirror(
    *,
    pypi_index_url: str,
    hf_endpoint: str = "https://hf-mirror.com",
    modelscope_enabled: bool = False,
    allow_http: bool = False,
) -> MirrorPreset:
    """Create a validated custom mirror preset."""

    valid_pypi = validate_mirror_url(pypi_index_url, allow_http=allow_http)
    valid_hf = validate_mirror_url(hf_endpoint, allow_http=allow_http)
    host = urlparse(valid_pypi).hostname or ""
    return MirrorPreset(
        preset_id="custom",
        display_name_zh="自定义镜像",
        display_name_en="Custom Mirror",
        region="CUSTOM",
        pypi_index_url=valid_pypi,
        pypi_trusted_host=host,
        hf_endpoint=valid_hf,
        modelscope_enabled=modelscope_enabled,
        description_zh=f"自定义 PyPI 源：{valid_pypi}",
        description_en=f"Custom PyPI index: {valid_pypi}",
    )


@dataclass(frozen=True, slots=True)
class MirrorProbeResult:
    """Latency & reachability measurement for a single mirror preset."""

    preset_id: str
    reachable: bool
    latency_ms: float | None = None
    http_status: int | None = None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "preset_id": self.preset_id,
            "reachable": self.reachable,
            "latency_ms": self.latency_ms,
            "http_status": self.http_status,
            "error": self.error,
        }


MirrorProbeFn = Callable[[MirrorPreset], MirrorProbeResult]


def rank_mirror_probes(
    probes: Sequence[MirrorProbeResult],
) -> tuple[MirrorProbeResult, ...]:
    """Sort mirror probe results: reachable first, then lowest latency."""

    def _sort_key(item: MirrorProbeResult) -> tuple[int, float, str]:
        if not item.reachable:
            return (1, float("inf"), item.preset_id)
        latency = item.latency_ms if item.latency_ms is not None else float("inf")
        return (0, latency, item.preset_id)

    return tuple(sorted(probes, key=_sort_key))


def recommend_mirror(
    probes: Sequence[MirrorProbeResult],
    *,
    prefer_china: bool = True,
) -> MirrorPreset:
    """Choose the best mirror preset based on probe results and region hint."""

    ranked = rank_mirror_probes(probes)
    for result in ranked:
        if result.reachable and result.preset_id in _PRESETS_BY_ID:
            return _PRESETS_BY_ID[result.preset_id]
    return get_mirror_preset("tsinghua" if prefer_china else "official")


@dataclass(frozen=True, slots=True)
class OfflineModelBundleReport:
    """Inspection report for a user-supplied offline OCR model archive/folder."""

    bundle_path: str
    valid: bool
    detected_engines: tuple[str, ...] = ()
    total_files: int = 0
    total_bytes: int = 0
    missing_items: tuple[str, ...] = ()
    notes: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {
            "bundle_path": self.bundle_path,
            "valid": self.valid,
            "detected_engines": list(self.detected_engines),
            "total_files": self.total_files,
            "total_bytes": self.total_bytes,
            "missing_items": list(self.missing_items),
            "notes": list(self.notes),
        }


_ENGINE_MARKERS: Mapping[str, tuple[str, ...]] = {
    "paddleocr": ("inference.pdmodel", "inference.json", "inference.pdiparams", "ppocr"),
    "mineru": ("doclayout", "mfd", "mfr", "mineru", "magic-pdf.json"),
    "surya": ("surya", "surya_ocr"),
}


def inspect_offline_model_bundle(bundle_dir: Path) -> OfflineModelBundleReport:
    """Inspect a local directory to check which offline OCR models are present."""

    if not bundle_dir.exists():
        return OfflineModelBundleReport(
            bundle_path=str(bundle_dir),
            valid=False,
            missing_items=("bundle directory does not exist",),
        )
    if not bundle_dir.is_dir():
        return OfflineModelBundleReport(
            bundle_path=str(bundle_dir),
            valid=False,
            missing_items=("bundle path is not a directory",),
        )

    total_files = 0
    total_bytes = 0
    rel_names: list[str] = []
    for entry in bundle_dir.rglob("*"):
        if entry.is_file():
            total_files += 1
            try:
                total_bytes += entry.stat().st_size
            except OSError:
                pass
            rel_names.append(entry.relative_to(bundle_dir).as_posix().lower())

    detected: list[str] = []
    for engine, markers in _ENGINE_MARKERS.items():
        if any(any(marker in name for marker in markers) for name in rel_names):
            detected.append(engine)

    notes: list[str] = []
    manifest_file = bundle_dir / "scribeforge-models-manifest.json"
    if manifest_file.is_file():
        try:
            payload = json.loads(manifest_file.read_text(encoding="utf-8"))
            if isinstance(payload, dict) and payload.get("version"):
                notes.append(f"manifest version: {payload['version']}")
        except (OSError, ValueError):
            notes.append("manifest file present but unreadable")

    missing: list[str] = []
    if not detected:
        missing.append("no recognized PaddleOCR, MinerU, or Surya model files found")
    return OfflineModelBundleReport(
        bundle_path=str(bundle_dir),
        valid=bool(detected) and total_files > 0,
        detected_engines=tuple(sorted(detected)),
        total_files=total_files,
        total_bytes=total_bytes,
        missing_items=tuple(missing),
        notes=tuple(notes),
    )
