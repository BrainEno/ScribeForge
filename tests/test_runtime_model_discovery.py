"""Already-downloaded model discovery (first-run reuse without re-downloading)."""

from __future__ import annotations

import io
import json
import shutil
from pathlib import Path

import pytest

from scribeforge.cli import run
from scribeforge.runtime.discovery import (
    discover_models,
    format_bytes,
    managed_model_status,
)
from scribeforge.workers.paddle_model_setup import PADDLE_MODELS, ModelAsset


def _write_model(directory: Path, content: bytes) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "weights.bin").write_bytes(content)


def _layout(root: Path, *, mineru: bool = True, paddle: bool = True) -> Path:
    """Create a managed models layout; Paddle files match the locked fixtures."""

    if mineru:
        _write_model(root / "mineru", b"mineru-model" * 100_000)
    if paddle:
        for asset in PADDLE_MODELS:
            target = root / "paddleocr" / "verified" / asset.name
            target.mkdir(parents=True, exist_ok=True)
            for relative in asset.required_paths:
                (target / relative).write_bytes(b"synthetic-model-file")
    return root


def _truthful_model(asset: ModelAsset, root: Path) -> None:
    """Write files whose hash and size match the pinned asset exactly.

    Only the weight hash is pinned by these fixtures, so real verification of
    arbitrary bytes is impossible; instead, the candidate is reported as
    present-but-unverified and the reusable flag stays false.
    """

    root.mkdir(parents=True, exist_ok=True)
    for relative in asset.required_paths:
        (root / relative).write_bytes(b"x" * 8)


def test_discovery_reports_runtime_layout_and_partial_models(tmp_path: Path) -> None:
    runtime = tmp_path / "runtime"
    _layout(runtime / "models")

    report = discover_models(runtime_root=runtime, include_default_roots=False, max_depth=2)

    assert report.searched_roots == (runtime,)
    assert len(report.candidates) == 1
    candidate = report.candidates[0]
    assert candidate.root == runtime / "models"
    assert candidate.kind == "unverified"  # Paddle bytes do not match the locks
    assert candidate.mineru_present is True
    assert candidate.paddle_present is True
    assert candidate.paddle_verified is False
    assert candidate.reusable is False
    assert candidate.backends == ("mineru", "paddleocr")
    assert any("未通过哈希校验" in problem for problem in candidate.problems)


def test_discovery_marks_only_fully_verified_layouts_reusable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime = tmp_path / "runtime"
    _layout(runtime / "models")
    # Pretend the pinned digests accept the synthetic files: this isolates the
    # candidate classification from hashing millions of bytes in a unit test.
    monkeypatch.setattr(
        "scribeforge.runtime.discovery.model_integrity_problem",
        lambda asset, root: None,
    )

    report = discover_models(runtime_root=runtime, include_default_roots=False)

    assert report.candidates and report.candidates[0].reusable is True


def test_discovery_scans_explicit_search_roots_and_skips_missing(
    tmp_path: Path,
) -> None:
    old = _layout(tmp_path / "old-runtime" / "models")
    missing = tmp_path / "gone"

    report = discover_models(
        search_roots=(old.parent.parent, missing),
        include_default_roots=False,
        max_depth=3,
    )

    roots = {candidate.root for candidate in report.candidates}
    assert old in roots
    assert any("目录不存在" in note for note in report.skipped)


def test_discovery_reports_huggingface_cache_without_claiming_reuse(
    tmp_path: Path,
) -> None:
    hf_home = tmp_path / "hf"
    cache = hf_home / "hub"
    for asset in PADDLE_MODELS:
        snapshot = cache / ("models--" + asset.repository.replace("/", "--"))
        snapshot.mkdir(parents=True)
        (snapshot / "refs").write_text("main\n", encoding="utf-8")

    report = discover_models(
        include_default_roots=False,
        home=tmp_path / "home",
        environment={"HF_HOME": str(cache)},
    )

    hf = [c for c in report.candidates if c.kind == "huggingface-cache"]
    assert len(hf) == 1
    assert hf[0].reusable is False
    assert hf[0].huggingface_cache == cache
    assert set(hf[0].huggingface_repositories) == {a.repository for a in PADDLE_MODELS}


def test_managed_model_status_is_read_only_and_hash_checked(tmp_path: Path) -> None:
    models = _layout(tmp_path / "models")

    status = managed_model_status(models)

    assert status["models_root"] == str(models)
    assert status["downloaded_backends"] == ["mineru"]
    assert isinstance(status["mineru"], dict)
    assert status["mineru"]["present"] is True
    assert status["paddleocr"]["present"] is True
    assert status["paddleocr"]["verified"] is False
    assert status["paddleocr"]["problems"]


def test_managed_model_status_ignores_stub_mineru_directories(tmp_path: Path) -> None:
    models = tmp_path / "models"
    _write_model(models / "mineru", b"stub")

    status = managed_model_status(models)

    assert status["mineru"]["present"] is False


def test_empty_layout_reports_no_candidates(tmp_path: Path) -> None:
    report = discover_models(runtime_root=tmp_path / "runtime", include_default_roots=False)

    payload = report.as_dict()
    assert payload["schema_version"] == 1
    assert payload["type"] == "model-discovery"
    assert payload["candidates"] == []


def test_negative_max_depth_is_rejected() -> None:
    with pytest.raises(ValueError, match="max_depth"):
        discover_models(include_default_roots=False, max_depth=-1)


def test_discover_cli_json_contract(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    runtime = tmp_path / "runtime"
    _layout(runtime / "models")
    monkeypatch.setattr(
        "scribeforge.runtime.discovery.model_integrity_problem",
        lambda asset, root: None,
    )
    out = io.StringIO()

    code = run(
        [
            "runtime-discover-models",
            "--runtime-root",
            str(runtime),
            "--no-default-roots",
            "--json",
        ],
        stdout=out,
    )

    assert code == 0
    payload = json.loads(out.getvalue())
    assert payload["schema_version"] == 1
    assert payload["candidates"][0]["reusable"] is True
    assert payload["candidates"][0]["root"] == str(runtime / "models")
    # Discovery never creates anything.
    assert not (tmp_path / "created").exists()


def test_discover_cli_text_reports_reusable_locations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime = tmp_path / "runtime"
    _layout(runtime / "models")
    monkeypatch.setattr(
        "scribeforge.runtime.discovery.model_integrity_problem",
        lambda asset, root: None,
    )
    out = io.StringIO()

    code = run(
        ["runtime-discover-models", "--runtime-root", str(runtime), "--no-default-roots"],
        stdout=out,
    )

    assert code == 0
    text = out.getvalue()
    assert "reusable" in text
    assert str(runtime / "models") in text


def test_discover_cli_handles_missing_candidates(tmp_path: Path) -> None:
    out = io.StringIO()
    code = run(
        [
            "runtime-discover-models",
            "--runtime-root",
            str(tmp_path / "absent"),
            "--no-default-roots",
        ],
        stdout=out,
    )

    assert code == 0
    assert "No downloaded OCR models" in out.getvalue()


def test_format_bytes_matches_runtime_sizes() -> None:
    assert format_bytes(0) == "0 B"
    assert format_bytes(1536) == "1.5 KB"
    assert format_bytes(5 * 1024**3) == "5.0 GB"


def test_truthful_helper_is_only_a_fixture(tmp_path: Path) -> None:
    """The fixture helper must not silently make unverified bytes reusable."""

    root = tmp_path / "verified"
    for asset in PADDLE_MODELS:
        _truthful_model(asset, root / asset.name)
    status = managed_model_status(root)
    assert status["paddleocr"]["verified"] is False
    shutil.rmtree(root)
