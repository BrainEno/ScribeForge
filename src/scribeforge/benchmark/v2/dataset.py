"""Benchmark 2.0 reproducible dataset catalog, SHA-256 verification, and annotation scaffold.

Enforces two core governance rules:
1. Every sample records its source file, SHA-256, page range, document type,
   ground truth provenance, and version.
2. Ground truth MUST originate from human verification or deterministic
   author-created fixtures; using raw OCR engine output as ground truth is
   explicitly rejected.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

DATASET_SCHEMA_VERSION = 2

VALID_GROUND_TRUTH_ORIGINS = frozenset(
    {
        "human-verified",
        "human-single-pass",
        "author-deterministic",
        "pending-human-annotation",
    }
)

FORBIDDEN_GROUND_TRUTH_ORIGINS = frozenset(
    {
        "ocr-engine-output",
        "mineru-output",
        "paddleocr-output",
        "auto-generated-ocr",
    }
)

VALID_DOCUMENT_TYPES = frozenset(
    {
        "modern-novel",
        "ancient-vertical",
        "academic-footnotes",
        "tabular-mixed",
        "multicolumn",
        "bilingual",
        "scan-degraded",
    }
)


class DatasetValidationError(ValueError):
    """Raised when a Benchmark 2.0 dataset manifest or sample fails validation."""


@dataclass(frozen=True)
class DatasetV2Sample:
    """One reproducible benchmark sample with verified provenance and GT pointers."""

    sample_id: str
    source_path: str
    source_sha256: str
    page_range: str
    document_type: str
    language: str
    direction: str
    ground_truth_origin: str
    ground_truth_text_path: str | None = None
    ground_truth_structure_path: str | None = None
    version: str = "1.0.0"
    notes: str = ""
    quality_targets: dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class DatasetV2Manifest:
    """Versioned catalog of Benchmark 2.0 samples."""

    schema_version: int
    dataset_id: str
    version: str
    description: str
    samples: tuple[DatasetV2Sample, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "dataset_id": self.dataset_id,
            "version": self.version,
            "description": self.description,
            "samples": [sample.to_dict() for sample in self.samples],
        }


def sha256_file(path: Path) -> str:
    """Compute lowercase SHA-256 hex digest of a file."""

    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_dataset_manifest(manifest_path: Path) -> DatasetV2Manifest:
    """Load and structurally validate a Benchmark 2.0 dataset manifest."""

    raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise DatasetValidationError(f"dataset manifest must be a JSON object: {manifest_path}")
    if raw.get("schema_version") != DATASET_SCHEMA_VERSION:
        raise DatasetValidationError(
            f"expected dataset schema_version={DATASET_SCHEMA_VERSION}, "
            f"got {raw.get('schema_version')!r}"
        )
    raw_samples = raw.get("samples")
    if not isinstance(raw_samples, list) or not raw_samples:
        raise DatasetValidationError("dataset manifest must contain a non-empty 'samples' list")

    samples: list[DatasetV2Sample] = []
    seen_ids: set[str] = set()
    for item in raw_samples:
        if not isinstance(item, dict):
            raise DatasetValidationError("each dataset sample must be a JSON object")
        sample_id = str(item["sample_id"]).strip()
        if not sample_id or sample_id in seen_ids:
            raise DatasetValidationError(f"invalid or duplicate sample_id: {sample_id!r}")
        seen_ids.add(sample_id)

        origin = str(item["ground_truth_origin"]).strip().lower()
        if origin in FORBIDDEN_GROUND_TRUTH_ORIGINS:
            raise DatasetValidationError(
                f"sample {sample_id!r} uses forbidden OCR-derived ground_truth_origin={origin!r}; "
                "ground truth must be human-verified or author-deterministic"
            )
        if origin not in VALID_GROUND_TRUTH_ORIGINS:
            raise DatasetValidationError(
                f"sample {sample_id!r} has unknown ground_truth_origin={origin!r}"
            )

        doc_type = str(item["document_type"]).strip().lower()
        if doc_type not in VALID_DOCUMENT_TYPES:
            raise DatasetValidationError(
                f"sample {sample_id!r} has unknown document_type={doc_type!r}"
            )

        samples.append(
            DatasetV2Sample(
                sample_id=sample_id,
                source_path=str(item["source_path"]),
                source_sha256=str(item["source_sha256"]).lower(),
                page_range=str(item["page_range"]),
                document_type=doc_type,
                language=str(item.get("language", "und")),
                direction=str(item.get("direction", "horizontal-lr")),
                ground_truth_origin=origin,
                ground_truth_text_path=(
                    str(item["ground_truth_text_path"])
                    if item.get("ground_truth_text_path")
                    else None
                ),
                ground_truth_structure_path=(
                    str(item["ground_truth_structure_path"])
                    if item.get("ground_truth_structure_path")
                    else None
                ),
                version=str(item.get("version", "1.0.0")),
                notes=str(item.get("notes", "")),
                quality_targets={
                    str(k): float(v) for k, v in dict(item.get("quality_targets", {})).items()
                },
            )
        )

    return DatasetV2Manifest(
        schema_version=DATASET_SCHEMA_VERSION,
        dataset_id=str(raw["dataset_id"]),
        version=str(raw.get("version", "1.0.0")),
        description=str(raw.get("description", "")),
        samples=tuple(samples),
    )


def validate_dataset_files(
    manifest: DatasetV2Manifest,
    root: Path,
) -> list[str]:
    """Verify every referenced source file exists, matches SHA-256, and GT files exist."""

    problems: list[str] = []
    for sample in manifest.samples:
        src = (root / sample.source_path).resolve()
        if not src.is_file():
            problems.append(f"{sample.sample_id}: missing source file {sample.source_path}")
        else:
            actual_sha = sha256_file(src)
            if actual_sha != sample.source_sha256:
                problems.append(
                    f"{sample.sample_id}: source SHA-256 mismatch "
                    f"(expected {sample.source_sha256[:12]}..., got {actual_sha[:12]}...)"
                )

        if sample.ground_truth_text_path:
            gt_txt = (root / sample.ground_truth_text_path).resolve()
            if not gt_txt.is_file():
                problems.append(
                    f"{sample.sample_id}: missing ground_truth_text_path "
                    f"{sample.ground_truth_text_path}"
                )
        elif sample.ground_truth_origin != "pending-human-annotation":
            problems.append(
                f"{sample.sample_id}: ground_truth_origin={sample.ground_truth_origin!r} "
                "requires ground_truth_text_path"
            )

        if sample.ground_truth_structure_path:
            gt_struct = (root / sample.ground_truth_structure_path).resolve()
            if not gt_struct.is_file():
                problems.append(
                    f"{sample.sample_id}: missing ground_truth_structure_path "
                    f"{sample.ground_truth_structure_path}"
                )
            else:
                try:
                    parsed = json.loads(gt_struct.read_text(encoding="utf-8"))
                    if not isinstance(parsed, dict):
                        problems.append(
                            f"{sample.sample_id}: ground_truth_structure_path must be JSON object"
                        )
                except json.JSONDecodeError as exc:
                    problems.append(
                        f"{sample.sample_id}: invalid JSON in ground_truth_structure_path: {exc}"
                    )
    return problems


def compute_dataset_sha256(manifest: DatasetV2Manifest, root: Path) -> str:
    """Compute a deterministic fingerprint over all sample source & GT hashes."""

    digest = hashlib.sha256()
    digest.update(f"{manifest.dataset_id}:{manifest.version}\n".encode())
    for sample in sorted(manifest.samples, key=lambda item: item.sample_id):
        digest.update(
            f"{sample.sample_id}|{sample.source_sha256}|{sample.page_range}|"
            f"{sample.document_type}|{sample.ground_truth_origin}|{sample.version}\n".encode()
        )
        if sample.ground_truth_text_path:
            gt_path = (root / sample.ground_truth_text_path).resolve()
            if gt_path.is_file():
                digest.update(f"gt_text:{sha256_file(gt_path)}\n".encode())
        if sample.ground_truth_structure_path:
            st_path = (root / sample.ground_truth_structure_path).resolve()
            if st_path.is_file():
                digest.update(f"gt_struct:{sha256_file(st_path)}\n".encode())
    return digest.hexdigest()


def init_sample_scaffold(
    *,
    output_dir: Path,
    sample_id: str,
    source_file: Path,
    page_range: str,
    document_type: str,
    language: str = "zh",
    direction: str = "horizontal-lr",
    notes: str = "",
) -> dict[str, Any]:
    """Create a human-annotation scaffold for a new PDF/image sample without faking GT."""

    if not source_file.is_file():
        raise FileNotFoundError(f"source file not found: {source_file}")
    if document_type not in VALID_DOCUMENT_TYPES:
        raise DatasetValidationError(f"unsupported document_type: {document_type!r}")

    sample_dir = output_dir / sample_id
    sample_dir.mkdir(parents=True, exist_ok=True)
    gt_text_path = sample_dir / "ground_truth.txt"
    gt_struct_path = sample_dir / "ground_truth_structure.json"
    if not gt_text_path.exists():
        gt_text_path.write_text("", encoding="utf-8")
    if not gt_struct_path.exists():
        template = {
            "sample_id": sample_id,
            "annotation_status": "pending-human-annotation",
            "headings": [],
            "chapter_hierarchy": [],
            "paragraphs": [],
            "headers_footers": [],
            "footnotes": [],
            "tables": [],
            "figures": [],
            "cross_page_paragraphs": [],
            "multicolumn_order": [],
            "special_chars": [],
        }
        gt_struct_path.write_text(
            json.dumps(template, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    entry = DatasetV2Sample(
        sample_id=sample_id,
        source_path=str(source_file),
        source_sha256=sha256_file(source_file),
        page_range=page_range,
        document_type=document_type,
        language=language,
        direction=direction,
        ground_truth_origin="pending-human-annotation",
        ground_truth_text_path=str(gt_text_path),
        ground_truth_structure_path=str(gt_struct_path),
        version="0.1.0",
        notes=notes or "Scaffold created; awaiting human ground-truth transcription.",
    )
    meta_path = sample_dir / "sample_entry.json"
    meta_path.write_text(
        json.dumps(entry.to_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return entry.to_dict()
