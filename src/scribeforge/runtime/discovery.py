"""Discover already-downloaded OCR models on this machine.

The runtime manager can only reuse models through an explicit, pinned model
binding (``--model-location``).  Until now the user had to know that layout by
heart.  This module answers the question a first-run user actually has --
*"I already downloaded these models somewhere; can ScribeForge use them
instead of downloading again?"* -- by scanning a small, bounded set of
locations and reporting what it found.

Discovery is read-only and deliberately conservative:

* A candidate is only marked ``reusable`` when the *whole* managed layout the
  runtime expects is present (a non-empty ``mineru`` directory plus the two
  locked PP-OCRv4 directories with their required files).
* Paddle weights are additionally hash-verified against the pinned snapshots
  before reuse is claimed.  MinerU weights cannot be hash-verified here
  because their manifests belong to MinerU itself, so a MinerU directory is
  reported as present but marked ``mineru_verified=False``.
* Nothing is copied, moved or deleted.  External model directories stay owned
  by the user; cleanup never touches them.

The report is exposed as ``scribeforge runtime-discover-models --json`` and
rendered by the desktop client's setup flow.
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from scribeforge.workers.paddle_model_setup import (
    PADDLE_MODELS,
    ModelAsset,
    model_integrity_problem,
)

#: Directory names that are never model roots and are expensive to walk.
SKIPPED_DIRECTORY_NAMES = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "node_modules",
        "__pycache__",
        "Windows",
        "System32",
        "System Volume Information",
        "$Recycle.Bin",
        # Transient installs are never reusable once their parent is gone.
        "Temp",
        "temp",
        "tmp",
    }
)

#: Upper bound on directory entries inspected per directory during a scan.
MAX_ENTRIES_PER_DIRECTORY = 4096
#: Upper bound on candidate roots returned by a single discovery run.
MAX_CANDIDATES = 50
#: Bounded walk depth.  The runtime layout is at most ``<root>/models``.
MAX_DEPTH = 3


@dataclass(frozen=True, slots=True)
class ModelCandidate:
    """One directory that may hold reusable OCR models."""

    root: Path
    kind: str
    sources: tuple[str, ...]
    mineru_path: Path | None
    mineru_present: bool
    paddle_path: Path | None
    paddle_present: bool
    paddle_verified: bool
    model_bytes: int
    problems: tuple[str, ...] = ()
    huggingface_cache: Path | None = None
    huggingface_repositories: tuple[str, ...] = ()

    @property
    def reusable(self) -> bool:
        """True when ``--model-location`` would accept this directory."""

        return self.mineru_present and self.paddle_present and self.paddle_verified

    @property
    def backends(self) -> tuple[str, ...]:
        names: list[str] = []
        if self.mineru_present:
            names.append("mineru")
        if self.paddle_present:
            names.append("paddleocr")
        return tuple(names)

    def as_dict(self) -> dict[str, Any]:
        return {
            "root": str(self.root),
            "kind": self.kind,
            "sources": list(self.sources),
            "reusable": self.reusable,
            "backends": list(self.backends),
            "mineru_path": str(self.mineru_path) if self.mineru_path else None,
            "mineru_present": self.mineru_present,
            "paddle_path": str(self.paddle_path) if self.paddle_path else None,
            "paddle_present": self.paddle_present,
            "paddle_verified": self.paddle_verified,
            "model_bytes": self.model_bytes,
            "problems": list(self.problems),
            "huggingface_cache": (str(self.huggingface_cache) if self.huggingface_cache else None),
            "huggingface_repositories": list(self.huggingface_repositories),
        }


@dataclass(frozen=True, slots=True)
class DiscoveryReport:
    searched_roots: tuple[Path, ...]
    candidates: tuple[ModelCandidate, ...] = field(default_factory=tuple)
    skipped: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "type": "model-discovery",
            "searched_roots": [str(root) for root in self.searched_roots],
            "candidates": [candidate.as_dict() for candidate in self.candidates],
            "skipped": list(self.skipped),
        }


def _non_empty_directory(path: Path) -> bool:
    try:
        with os.scandir(path) as entries:
            for _ in entries:
                return True
    except OSError:
        return False
    return False


def _required_files_present(asset: ModelAsset, root: Path) -> bool:
    return all((root / relative).is_file() for relative in asset.required_paths)


def _paddle_problems(models_root: Path) -> tuple[list[str], bool]:
    """Return (problems, verified) for the locked Paddle model directories."""

    verified_root = models_root / "paddleocr" / "verified"
    problems: list[str] = []
    verified = True
    for asset in PADDLE_MODELS:
        directory = verified_root / asset.name
        if not _non_empty_directory(directory):
            problems.append(f"缺少 {asset.name} 模型目录：{directory}")
            verified = False
            continue
        if not _required_files_present(asset, directory):
            missing = [
                relative
                for relative in asset.required_paths
                if not (directory / relative).is_file()
            ]
            problems.append(f"{asset.name} 缺少文件：{', '.join(missing)}")
            verified = False
            continue
        problem = model_integrity_problem(asset, directory)
        if problem is not None:
            problems.append(f"{asset.name} 未通过哈希校验：{problem}")
            verified = False
    return problems, verified


def _directory_size(root: Path, *, limit_bytes: int = 0) -> int:
    """Bounded, symlink-safe directory size used only for display."""

    total = 0
    stack = [root]
    visited = 0
    while stack and visited < 200_000:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    visited += 1
                    if visited >= 200_000:
                        break
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
        if limit_bytes and total > limit_bytes:
            break
    return total


def _huggingface_cache_repositories(cache_root: Path) -> tuple[Path | None, list[str]]:
    """Pinned Paddle repositories already present in a Hugging Face cache.

    Only the two locked PP-OCRv4 repositories count; a cache that merely
    exists (but holds no relevant snapshot) is not reported, so the UI does
    not imply a download can be skipped when it cannot.
    """

    repositories: list[str] = []
    for asset in PADDLE_MODELS:
        directory = cache_root / ("models--" + asset.repository.replace("/", "--"))
        if directory.is_dir() and _non_empty_directory(directory):
            repositories.append(asset.repository)
    return (cache_root if repositories else None), repositories


def _check_models_root(root: Path) -> ModelCandidate | None:
    """Inspect one directory as a candidate *models* root (not a runtime root)."""

    mineru = root / "mineru"
    paddle = root / "paddleocr" / "verified"
    mineru_present = _non_empty_directory(mineru)
    paddle_present = _non_empty_directory(paddle)
    if not mineru_present and not paddle_present:
        return None
    problems, verified = _paddle_problems(root) if paddle_present else ([], False)
    hug, repositories = _huggingface_cache_repositories(root)
    if mineru_present and paddle_present:
        kind = "managed" if verified else "unverified"
    else:
        kind = "partial"
    return ModelCandidate(
        root=root,
        kind=kind,
        sources=(),
        mineru_path=mineru if mineru_present else None,
        mineru_present=mineru_present,
        paddle_path=paddle if paddle_present else None,
        paddle_present=paddle_present,
        paddle_verified=verified,
        model_bytes=_directory_size(root),
        problems=tuple(problems),
        huggingface_cache=hug,
        huggingface_repositories=tuple(repositories),
    )


def _candidate_at(directory: Path, *, source: str) -> list[ModelCandidate]:
    """Candidate layouts that may live directly under ``directory``."""

    found: list[ModelCandidate] = []
    # A runtime root keeps models beside its environments: <root>/models/...
    nested = _check_models_root(directory / "models")
    if nested is not None:
        found.append(replace_sources(nested, source, "runtime-layout"))
    direct = _check_models_root(directory)
    if direct is not None:
        found.append(replace_sources(direct, source, "models-directory"))
    return found


def _huggingface_candidate(roots: Sequence[Path]) -> ModelCandidate | None:
    """A Hugging Face cache holding the locked Paddle snapshots.

    This is reported separately from a managed layout: it proves a download
    can be skipped, but the weights still have to be materialised into the
    verified ``paddleocr/verified`` layout before ``--model-location`` accepts
    them, so ``reusable`` stays False and the UI says so.
    """

    for root in roots:
        if not root.is_dir():
            continue
        cache, repositories = _huggingface_cache_repositories(root)
        if cache is None:
            continue
        return ModelCandidate(
            root=cache,
            kind="huggingface-cache",
            sources=("huggingface-cache",),
            mineru_path=None,
            mineru_present=False,
            paddle_path=None,
            paddle_present=False,
            paddle_verified=False,
            model_bytes=_directory_size(cache),
            problems=(),
            huggingface_cache=cache,
            huggingface_repositories=tuple(repositories),
        )
    return None


def replace_sources(candidate: ModelCandidate, *sources: str) -> ModelCandidate:
    merged = tuple(dict.fromkeys((*candidate.sources, *sources)))
    return ModelCandidate(
        root=candidate.root,
        kind=candidate.kind,
        sources=merged,
        mineru_path=candidate.mineru_path,
        mineru_present=candidate.mineru_present,
        paddle_path=candidate.paddle_path,
        paddle_present=candidate.paddle_present,
        paddle_verified=candidate.paddle_verified,
        model_bytes=candidate.model_bytes,
        problems=candidate.problems,
        huggingface_cache=candidate.huggingface_cache,
        huggingface_repositories=candidate.huggingface_repositories,
    )


def _walk(start: Path, *, depth: int, max_depth: int, source: str) -> list[ModelCandidate]:
    """Bounded breadth-limited walk collecting candidate roots."""

    results: list[ModelCandidate] = []
    if depth > max_depth:
        return results
    try:
        with os.scandir(start) as entries:
            children = []
            for index, entry in enumerate(entries):
                if index >= MAX_ENTRIES_PER_DIRECTORY:
                    break
                try:
                    if not entry.is_dir(follow_symlinks=False):
                        continue
                except OSError:
                    continue
                if entry.name in SKIPPED_DIRECTORY_NAMES:
                    continue
                children.append(Path(entry.path))
    except OSError:
        return results
    for child in children:
        results.extend(_candidate_at(child, source=source))
        if len(results) >= MAX_CANDIDATES:
            break
        # Only the layout-bearing names are worth descending into.
        if child.name in {"models", "runtime", "ScribeForge", "scribeforge"}:
            results.extend(_walk(child, depth=depth + 1, max_depth=max_depth, source=source))
        if len(results) >= MAX_CANDIDATES:
            break
    return results


def _default_search_roots(
    *, home: Path | None = None, environment: dict[str, str] | None = None
) -> list[Path]:
    env = os.environ if environment is None else environment
    user_home = Path.home() if home is None else home
    roots: list[Path] = []
    local = env.get("LOCALAPPDATA")
    if local:
        roots.append(Path(local) / "ScribeForge")
    appdata = env.get("APPDATA")
    if appdata:
        roots.append(Path(appdata) / "ScribeForge")
    roots.extend(
        [
            user_home / ".local" / "share" / "ScribeForge",
            user_home / "Library" / "Application Support" / "ScribeForge",
            user_home / "ScribeForge",
            user_home / "Documents" / "ScribeForge",
        ]
    )
    return roots


def discover_models(
    *,
    runtime_root: Path | None = None,
    search_roots: Sequence[Path] = (),
    include_default_roots: bool = True,
    max_depth: int = MAX_DEPTH,
    home: Path | None = None,
    environment: dict[str, str] | None = None,
) -> DiscoveryReport:
    """Scan bounded locations for reusable OCR models.

    ``runtime_root`` is inspected first (an existing installation usually
    already holds everything).  ``search_roots`` are inspected as given, and
    the small set of per-user application directories is added by default.
    Every directory is read only; failures are reported, never raised.
    """

    if max_depth < 0:
        raise ValueError("max_depth must not be negative")
    searched: list[Path] = []
    skipped: list[str] = []
    requested: list[Path] = []
    if runtime_root is not None:
        requested.append(runtime_root)
    requested.extend(search_roots)
    if include_default_roots:
        requested.extend(_default_search_roots(home=home, environment=environment))
    for path in requested:
        if path not in searched:
            searched.append(path)

    collected: dict[Path, ModelCandidate] = {}
    for root in searched:
        if not root.is_dir():
            skipped.append(f"{root}: 目录不存在")
            continue
        found = _candidate_at(root, source="explicit")
        found.extend(_walk(root, depth=0, max_depth=max_depth, source="explicit"))
        for candidate in found:
            existing = collected.get(candidate.root)
            if existing is None:
                collected[candidate.root] = candidate
            else:
                merged = replace_sources(existing, *candidate.sources)
                # Prefer the richer report when the same root is seen twice.
                if candidate.model_bytes > existing.model_bytes:
                    collected[candidate.root] = replace_sources(candidate, *existing.sources)
                else:
                    collected[candidate.root] = merged

    env = os.environ if environment is None else environment
    hf_roots = [
        Path(value) for key in ("HF_HOME", "HUGGINGFACE_HUB_CACHE") if (value := env.get(key))
    ]
    user_home = Path.home() if home is None else home
    hf_roots.extend(
        [
            user_home / ".cache" / "huggingface" / "hub",
            user_home / ".cache" / "huggingface",
        ]
    )
    hf_candidate = _huggingface_candidate(hf_roots)
    if hf_candidate is not None and hf_candidate.root not in collected:
        collected[hf_candidate.root] = hf_candidate

    ordered = sorted(
        collected.values(),
        key=lambda item: (not item.reusable, -item.model_bytes, str(item.root)),
    )
    return DiscoveryReport(
        searched_roots=tuple(searched),
        candidates=tuple(ordered[:MAX_CANDIDATES]),
        skipped=tuple(skipped),
    )


def format_bytes(value: int) -> str:
    """Human-readable byte size, matching ``runtime.sizes.format_bytes``."""

    size = float(value)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            if unit == "B":
                return f"{int(size)} {unit}"
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def candidate_lines(candidates: Iterable[ModelCandidate]) -> list[str]:
    """Plain-text rendering shared by the CLI and tests."""

    lines: list[str] = []
    for candidate in candidates:
        state = "可复用" if candidate.reusable else "不完整"
        backends = " + ".join(candidate.backends) if candidate.backends else "无"
        lines.append(
            f"{state}: {candidate.root} ({backends}, {format_bytes(candidate.model_bytes)})"
        )
        lines.extend(f"  - {problem}" for problem in candidate.problems)
        if candidate.huggingface_repositories:
            lines.append(
                "  - Hugging Face 缓存已包含：" + ", ".join(candidate.huggingface_repositories)
            )
    return lines


def _mineru_weight_bytes(mineru_root: Path) -> tuple[bool, int]:
    """Whether a MinerU model tree looks populated, and how large it is."""

    if not _non_empty_directory(mineru_root):
        return False, 0
    size = _directory_size(mineru_root)
    # MinerU's standard tier writes model weights, tokenizer files and JSON
    # manifests. A directory below this floor is a stub, not a usable model.
    return size >= 1_000_000, size


def managed_model_status(models_root: Path) -> dict[str, Any]:
    """Report which locked models an existing *managed* models directory holds.

    Used by ``runtime-status --json`` so the desktop UI can say "已检测到本地
    模型" and mark a reinstall as a no-op instead of asking the user to wait
    through a download that would be skipped anyway. Read-only.
    """

    mineru_root = models_root / "mineru"
    mineru_present, mineru_bytes = _mineru_weight_bytes(mineru_root)
    paddle_root = models_root / "paddleocr" / "verified"
    paddle_problems, paddle_verified = _paddle_problems(models_root)
    paddle_present = _non_empty_directory(paddle_root)
    hf_cache, hf_repositories = _huggingface_cache_repositories(
        models_root / "cache" / "huggingface"
    )
    return {
        "models_root": str(models_root),
        "models_root_exists": models_root.is_dir(),
        "mineru": {
            "present": mineru_present,
            "path": str(mineru_root),
            "bytes": mineru_bytes,
        },
        "paddleocr": {
            "present": paddle_present,
            "verified": paddle_verified,
            "path": str(paddle_root),
            "bytes": _directory_size(paddle_root) if paddle_present else 0,
            "problems": paddle_problems,
        },
        "huggingface_cache": {
            "present": hf_cache is not None,
            "path": str(hf_cache) if hf_cache is not None else None,
            "repositories": list(hf_repositories),
        },
        "downloaded_backends": [
            name
            for name, present in (("mineru", mineru_present), ("paddleocr", paddle_verified))
            if present
        ],
    }
