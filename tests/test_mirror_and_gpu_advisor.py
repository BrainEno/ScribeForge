"""Tests for mirror configuration, GPU/CPU advisor, and their CLI commands."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from scribeforge.cli import EXIT_OK, EXIT_PARTIAL, run
from scribeforge.runtime.gpu_advisor import (
    GpuDeviceInfo,
    HardwareSnapshot,
    recommend_acceleration,
)
from scribeforge.runtime.mirror_config import (
    BUILTIN_MIRROR_PRESETS,
    MirrorProbeResult,
    build_custom_mirror,
    get_mirror_preset,
    inspect_offline_model_bundle,
    rank_mirror_probes,
    recommend_mirror,
    validate_mirror_url,
)


def test_mirror_presets_and_env_generation() -> None:
    preset_ids = {p.preset_id for p in BUILTIN_MIRROR_PRESETS}
    assert {"tsinghua", "aliyun", "huawei", "official"} <= preset_ids
    tsinghua = get_mirror_preset("tsinghua")
    env = tsinghua.environment_overrides()
    assert env["PIP_INDEX_URL"] == tsinghua.pypi_index_url
    assert env["HF_ENDPOINT"] == tsinghua.hf_endpoint
    assert env["SCRIBEFORGE_MODEL_SOURCE"] == "modelscope"
    assert "-i" in tsinghua.pip_args()


def test_validate_mirror_url_and_custom_mirror() -> None:
    assert validate_mirror_url("https://pypi.tuna.tsinghua.edu.cn/simple").startswith("https://")
    assert validate_mirror_url("http://127.0.0.1:8080/simple", allow_http=True).startswith(
        "http://"
    )

    for bad in ("", "ftp://example.com/pypi", "https://", "https://user:pass@example.com/simple"):
        with pytest.raises(ValueError):
            validate_mirror_url(bad)

    custom = build_custom_mirror(
        pypi_index_url="https://mirror.example.org/simple",
        hf_endpoint="https://hf.example.org",
        modelscope_enabled=True,
    )
    assert custom.preset_id == "custom"
    assert custom.pypi_trusted_host == "mirror.example.org"
    assert custom.modelscope_enabled is True


def test_rank_mirror_probes_and_recommend() -> None:
    probes = [
        MirrorProbeResult("official", reachable=True, latency_ms=240.0, http_status=200),
        MirrorProbeResult("huawei", reachable=False, error="timeout"),
        MirrorProbeResult("aliyun", reachable=True, latency_ms=19.2, http_status=200),
        MirrorProbeResult("tsinghua", reachable=True, latency_ms=28.5, http_status=200),
    ]
    ranked = rank_mirror_probes(probes)
    assert ranked[0].preset_id == "aliyun"
    assert ranked[1].preset_id == "tsinghua"
    assert ranked[-1].preset_id == "huawei"
    assert recommend_mirror(probes).preset_id == "aliyun"

    # When nothing is reachable, fallback honors prefer_china
    unreachable = [MirrorProbeResult("tsinghua", reachable=False, error="dns")]
    assert recommend_mirror(unreachable, prefer_china=True).preset_id == "tsinghua"
    assert recommend_mirror(unreachable, prefer_china=False).preset_id == "official"


def test_inspect_offline_bundle_valid_and_incomplete(tmp_path: Path) -> None:
    missing_report = inspect_offline_model_bundle(tmp_path / "does-not-exist")
    assert missing_report.valid is False

    empty_dir = tmp_path / "empty_bundle"
    empty_dir.mkdir()
    empty_report = inspect_offline_model_bundle(empty_dir)
    assert empty_report.valid is False
    assert empty_report.detected_engines == ()

    full_dir = tmp_path / "full_bundle"
    (full_dir / "mineru").mkdir(parents=True)
    (full_dir / "paddleocr").mkdir(parents=True)
    (full_dir / "mineru" / "doclayout_yolo.safetensors").write_bytes(b"x" * 2048)
    (full_dir / "paddleocr" / "inference.pdmodel").write_bytes(b"y" * 1024)
    (full_dir / "scribeforge-models-manifest.json").write_text(
        json.dumps({"version": "2026.1"}), encoding="utf-8"
    )
    full_report = inspect_offline_model_bundle(full_dir)
    assert full_report.valid is True
    assert set(full_report.detected_engines) == {"mineru", "paddleocr"}
    assert full_report.total_bytes >= 3072
    assert any("2026.1" in n for n in full_report.notes)


@pytest.mark.parametrize(
    ("snapshot", "expected_mode"),
    [
        (
            HardwareSnapshot(
                os_name="windows",
                arch="x86_64",
                cpu_cores=16,
                ram_mb=32768,
                free_disk_mb=120000,
                gpus=(GpuDeviceInfo("NVIDIA GeForce RTX 4080", "nvidia", vram_mb=16384),),
            ),
            "cuda",
        ),
        (
            HardwareSnapshot(
                os_name="windows",
                arch="x86_64",
                cpu_cores=8,
                ram_mb=16384,
                free_disk_mb=60000,
                gpus=(GpuDeviceInfo("NVIDIA GeForce GTX 1650", "nvidia", vram_mb=4096),),
            ),
            "cuda",
        ),
        (
            HardwareSnapshot(
                os_name="macos",
                arch="arm64",
                cpu_cores=10,
                ram_mb=24576,
                free_disk_mb=80000,
                gpus=(GpuDeviceInfo("Apple M3 Pro", "apple"),),
            ),
            "mps",
        ),
        (
            HardwareSnapshot(
                os_name="windows",
                arch="x86_64",
                cpu_cores=8,
                ram_mb=16384,
                free_disk_mb=50000,
                gpus=(GpuDeviceInfo("AMD Radeon RX 6700 XT", "amd", vram_mb=12288),),
            ),
            "directml",
        ),
        (
            HardwareSnapshot(
                os_name="linux",
                arch="x86_64",
                cpu_cores=4,
                ram_mb=4096,
                free_disk_mb=2048,
                gpus=(),
            ),
            "cpu",
        ),
    ],
)
def test_recommend_acceleration_modes(snapshot: HardwareSnapshot, expected_mode: str) -> None:
    advice = recommend_acceleration(snapshot)
    assert advice.backend_mode == expected_mode
    assert advice.worker_concurrency >= 1
    assert advice.batch_size >= 1
    payload = advice.to_dict()
    assert payload["backend_mode"] == expected_mode
    if snapshot.free_disk_mb < 6144:
        assert advice.disk_ok is False
        assert any("磁盘" in w for w in advice.warnings_zh)
    if snapshot.ram_mb < 8192:
        assert any("内存" in w for w in advice.warnings_zh)


def test_cli_runtime_advisor_and_mirrors(tmp_path: Path) -> None:
    out_adv = io.StringIO()
    code_adv = run(["runtime-advisor", "--runtime-root", str(tmp_path), "--json"], stdout=out_adv)
    assert code_adv == EXIT_OK
    adv_payload = json.loads(out_adv.getvalue())
    assert adv_payload["schema_version"] == 1
    assert adv_payload["recommendation"]["backend_mode"] in {"cuda", "mps", "directml", "cpu"}

    out_list = io.StringIO()
    code_list = run(["runtime-mirrors", "--runtime-root", str(tmp_path), "--json"], stdout=out_list)
    assert code_list == EXIT_OK
    list_payload = json.loads(out_list.getvalue())
    assert list_payload["active"]["preset_id"] == "tsinghua"
    assert len(list_payload["presets"]) >= 4

    out_set = io.StringIO()
    code_set = run(
        [
            "runtime-mirrors",
            "--runtime-root",
            str(tmp_path),
            "--preset",
            "aliyun",
            "--json",
        ],
        stdout=out_set,
    )
    assert code_set == EXIT_OK
    set_payload = json.loads(out_set.getvalue())
    assert set_payload["active"]["preset_id"] == "aliyun"

    empty_bundle = tmp_path / "empty"
    empty_bundle.mkdir()
    out_bundle = io.StringIO()
    code_bundle = run(
        ["runtime-mirrors", "--inspect-bundle", str(empty_bundle), "--json"],
        stdout=out_bundle,
    )
    assert code_bundle == EXIT_PARTIAL
    bundle_payload = json.loads(out_bundle.getvalue())
    assert bundle_payload["valid"] is False
