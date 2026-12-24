from __future__ import annotations

import argparse
import atexit
import json
import os
import sys
import threading
from collections.abc import Mapping
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from scribeforge.workers.paddle_model_setup import PADDLE_MODELS, verify_paddle_model
from scribeforge.workers.protocol import (
    canonical_block_label,
    clamp_box,
    normalize_polygon,
    reported_direction,
    result_document,
    run_engine_command,
)


def locked_model_directories() -> dict[str, Path]:
    """Verify managed model content before every real worker invocation."""

    raw_root = os.environ.get("SCRIBEFORGE_PADDLE_MODELS_ROOT")
    if raw_root is None or not raw_root.strip():
        return {}
    root = Path(raw_root)
    paths: dict[str, Path] = {}
    for asset in PADDLE_MODELS:
        path = root / asset.name
        verify_paddle_model(asset, path)
        paths[asset.name] = path
    return paths


_WINDOWS_DLL_DIR_LOCK = threading.Lock()
_WINDOWS_DLL_DIR_HANDLES: dict[str, Any] = {}
_WINDOWS_DLL_ATEXIT_REGISTERED = False


def release_windows_nvidia_dll_dirs() -> None:
    """Release any retained ``os.add_dll_directory`` handles cleanly."""

    with _WINDOWS_DLL_DIR_LOCK:
        handles = list(_WINDOWS_DLL_DIR_HANDLES.values())
        _WINDOWS_DLL_DIR_HANDLES.clear()
    for handle in handles:
        close_fn = getattr(handle, "close", None)
        if callable(close_fn):
            try:
                close_fn()
            except Exception:  # noqa: BLE001, S110 - safe idempotent teardown
                pass


def _register_windows_nvidia_dll_dirs() -> None:
    """Expose bundled PyPI NVIDIA CUDA/cuDNN DLLs to PaddlePaddle on Windows.

    ``os.add_dll_directory`` unregisters the directory as soon as its returned
    handle is garbage-collected, so handles are retained in a module-level
    registry for the lifetime of the worker process and released at teardown.
    """

    global _WINDOWS_DLL_ATEXIT_REGISTERED
    if sys.platform != "win32":
        return
    nvidia_root = Path(sys.prefix) / "Lib" / "site-packages" / "nvidia"
    if not nvidia_root.is_dir():
        return
    dll_dirs = [str(p) for p in sorted(nvidia_root.glob("*/bin")) if p.is_dir()]
    if not dll_dirs:
        return
    with _WINDOWS_DLL_DIR_LOCK:
        current_path = os.environ.get("PATH", "")
        existing_entries = {
            os.path.normcase(os.path.normpath(entry))
            for entry in current_path.split(os.pathsep)
            if entry.strip()
        }
        missing: list[str] = []
        for dll_dir in dll_dirs:
            norm = os.path.normcase(os.path.normpath(dll_dir))
            if norm not in existing_entries:
                missing.append(dll_dir)
                existing_entries.add(norm)
        if missing:
            os.environ["PATH"] = (
                os.pathsep.join((*missing, current_path))
                if current_path
                else os.pathsep.join(missing)
            )
        add_dll = getattr(os, "add_dll_directory", None)
        if callable(add_dll):
            for dll_dir in dll_dirs:
                norm = os.path.normcase(os.path.normpath(dll_dir))
                if norm in _WINDOWS_DLL_DIR_HANDLES:
                    continue
                try:
                    handle = add_dll(dll_dir)
                except OSError:
                    continue
                if handle is not None:
                    _WINDOWS_DLL_DIR_HANDLES[norm] = handle
            if _WINDOWS_DLL_DIR_HANDLES and not _WINDOWS_DLL_ATEXIT_REGISTERED:
                atexit.register(release_windows_nvidia_dll_dirs)
                _WINDOWS_DLL_ATEXIT_REGISTERED = True


def detect_paddle_device() -> str:
    """Select the fastest available PaddlePaddle device ('gpu:0' or 'cpu').

    Honors an explicit ``SCRIBEFORGE_OCR_DEVICE`` override (e.g. ``cpu`` or
    ``gpu:0``). Otherwise probes ``paddle.device`` and selects ``gpu:0``
    whenever a CUDA-enabled PaddlePaddle build sees at least one GPU.
    """

    _register_windows_nvidia_dll_dirs()
    override = os.environ.get("SCRIBEFORGE_OCR_DEVICE", "").strip()
    if override:
        return override
    try:
        import paddle  # type: ignore[import-not-found]

        if paddle.device.is_compiled_with_cuda() and paddle.device.cuda.device_count() > 0:
            return "gpu:0"
    except Exception:  # noqa: BLE001 - CPU fallback on any probe error
        return "cpu"
    return "cpu"


def build_command(
    image: str,
    *,
    model_directories: Mapping[str, Path] | None = None,
    device: str | None = None,
) -> list[str]:
    command = [
        "paddleocr",
        "ocr",
        "--input",
        image,
        "--ocr_version",
        # PP-OCRv5/v6's current Transformers recognizers do not implement
        # PaddleX return_word_box; PP-OCRv4's CTC path does.
        "PP-OCRv4",
        "--use_doc_orientation_classify",
        "False",
        "--use_doc_unwarping",
        "False",
        "--use_textline_orientation",
        "False",
        "--return_word_box",
        "true",
    ]
    if device:
        command.extend(["--device", device])
    if model_directories:
        detection = model_directories.get("PP-OCRv4_mobile_det")
        recognition = model_directories.get("PP-OCRv4_mobile_rec")
        if detection is not None:
            command.extend(
                [
                    "--text_detection_model_name",
                    "PP-OCRv4_mobile_det",
                    "--text_detection_model_dir",
                    str(detection),
                ]
            )
        if recognition is not None:
            command.extend(
                [
                    "--text_recognition_model_name",
                    "PP-OCRv4_mobile_rec",
                    "--text_recognition_model_dir",
                    str(recognition),
                ]
            )
    return command


def _image_size(path: str) -> tuple[int, int]:
    from PIL import Image

    with Image.open(path) as image:
        return image.size


def _normalize_word_box(raw_box: Any, width: float, height: float) -> list[float]:
    """Normalize PaddleOCR's native word box ``[left, top, right, bottom]``."""

    if not isinstance(raw_box, list) or len(raw_box) != 4:
        raise TypeError("PaddleOCR word box must contain left, top, right, bottom")
    if any(not isinstance(value, (int, float)) or isinstance(value, bool) for value in raw_box):
        raise TypeError("PaddleOCR word box coordinates must be numeric")
    left, top, right, bottom = (float(value) for value in raw_box)
    if right < left or bottom < top:
        raise ValueError("PaddleOCR word box has reversed coordinates")
    return normalize_polygon(
        [[left, top], [right, top], [right, bottom], [left, bottom]],
        width,
        height,
    )


def extract_lines(raw: Any, image_size: tuple[int, int] | None = None) -> list[dict[str, Any]]:
    if isinstance(raw, list) and len(raw) == 1:
        raw = raw[0]
    if not isinstance(raw, dict):
        raise TypeError("unexpected PaddleOCR JSON output")

    texts: Any = raw.get("rec_texts", [])
    scores: Any = raw.get("rec_scores", [])
    polygons: Any = raw.get("rec_polys", raw.get("dt_polys", []))
    if (
        not isinstance(texts, list)
        or not isinstance(scores, list)
        or not isinstance(polygons, list)
    ):
        raise TypeError("PaddleOCR result arrays must be lists")
    if not (len(texts) == len(scores) == len(polygons)):
        raise ValueError("PaddleOCR result arrays have inconsistent lengths")
    if any(not isinstance(polygon, list) for polygon in polygons):
        raise TypeError("PaddleOCR polygon must be a list")

    width_value: Any = raw.get("width", raw.get("image_width"))
    height_value: Any = raw.get("height", raw.get("image_height"))
    if width_value is None or height_value is None:
        if image_size is None:
            raise ValueError("PaddleOCR result is missing page dimensions")
        width_value, height_value = image_size
    width = float(width_value)
    height = float(height_value)

    raw_word_text_groups = raw.get("text_word")
    raw_word_box_groups = raw.get("text_word_boxes")
    word_text_groups: list[Any] | None
    word_box_groups: list[Any] | None
    if raw_word_text_groups is None and raw_word_box_groups is None:
        # Older Paddle output and engines without native word boxes do not
        # provide token geometry. Never relabel the line polygon as a token.
        word_text_groups = None
        word_box_groups = None
    else:
        if not isinstance(raw_word_text_groups, list) or not isinstance(raw_word_box_groups, list):
            raise TypeError("PaddleOCR word outputs must be lists")
        if not (len(raw_word_text_groups) == len(raw_word_box_groups) == len(texts)):
            raise ValueError("PaddleOCR word arrays have inconsistent lengths")
        word_text_groups = raw_word_text_groups
        word_box_groups = raw_word_box_groups

    lines: list[dict[str, Any]] = []
    for line_index, (text, score, polygon) in enumerate(zip(texts, scores, polygons, strict=True)):
        if not isinstance(polygon, list):
            raise TypeError("PaddleOCR polygon must be a list")
        box = normalize_polygon(polygon, width, height)
        tokens: list[dict[str, Any]] | None = None
        if word_text_groups is not None and word_box_groups is not None:
            raw_word_texts = word_text_groups[line_index]
            raw_word_boxes = word_box_groups[line_index]
            if not isinstance(raw_word_texts, list) or not isinstance(raw_word_boxes, list):
                raise TypeError("PaddleOCR per-line word outputs must be lists")
            if len(raw_word_texts) != len(raw_word_boxes):
                raise ValueError("PaddleOCR per-line word arrays have inconsistent lengths")
            tokens = []
            for word_text, word_box in zip(raw_word_texts, raw_word_boxes, strict=True):
                if not isinstance(word_text, str):
                    raise TypeError("PaddleOCR word text must be a string")
                tokens.append(
                    {
                        "text": word_text,
                        # PaddleOCR exposes a line-level rec_score, not an
                        # independently calibrated score for each word.
                        "box": _normalize_word_box(word_box, width, height),
                    }
                )
        lines.append(
            {
                "text": str(text),
                "box": box,
                "confidence": float(score),
                "tokens": tokens,
            }
        )
    return lines


def _engine_direction(raw: Any) -> Any:
    """Return PP-OCR's own direction claim, or ``None`` when it makes none.

    Plain PP-OCR reports text-line polygons and scores; it does not classify a
    page as vertical. Decorated attributes such as ``text_direction`` only show
    up when the corresponding subtype pipeline is enabled, so absence is normal.
    """

    if not isinstance(raw, dict):
        return None
    return raw.get("text_direction") or raw.get("direction")


def _layout_blocks(raw: Any, lines: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Associate PP-Structure regions with OCR lines only when ownership is clear.

    Plain PP-OCR has no layout labels and returns no blocks.  When layout exists,
    a line is assigned only if its centre is inside a region, at least 60% of its
    box is covered, and exactly one region satisfies both tests.  Overlapping
    candidates, partial ownership and unassigned lines stay unknown: an empty
    ``0:0`` range cannot represent that distinction downstream.  Non-contiguous
    assignments become separate blocks rather than swallowing another region's
    lines into one fabricated range.
    """

    if not isinstance(raw, list) and not isinstance(raw, dict):
        return []
    if isinstance(raw, list) and len(raw) == 1:
        raw = raw[0]
    if not isinstance(raw, dict):
        return []
    layout = raw.get("layout_det_res") or raw.get("layout")
    if not isinstance(layout, list):
        return []
    if lines is None:
        try:
            lines = extract_lines(raw)
        except (TypeError, ValueError):
            return []
    if not lines:
        return []

    regions: list[tuple[str, list[float]]] = []
    for region in layout:
        if not isinstance(region, dict):
            continue
        label = canonical_block_label(region.get("label") or region.get("type"))
        raw_box = region.get("bbox") or region.get("box")
        if not isinstance(raw_box, list) or len(raw_box) != 4:
            continue
        # PP-Structure commonly puts image dimensions on the result document,
        # not on each layout region.  Copy them only for coordinate conversion;
        # the worker's source JSON is never mutated.
        conversion_region = region
        if not (
            isinstance(region.get("width"), (int, float))
            and isinstance(region.get("height"), (int, float))
        ):
            width = raw.get("width", raw.get("image_width"))
            height = raw.get("height", raw.get("image_height"))
            if isinstance(width, (int, float)) and isinstance(height, (int, float)):
                conversion_region = {**region, "width": width, "height": height}
        try:
            box = _normalized_box(raw_box, conversion_region)
        except (TypeError, ValueError):
            continue
        regions.append((label, box))
    if not regions:
        return []

    assigned: list[list[int]] = [[] for _ in regions]
    for line_index, line in enumerate(lines):
        raw_line_box = line.get("box")
        if not isinstance(raw_line_box, list) or len(raw_line_box) != 4:
            continue
        try:
            x, y, width, height = (float(value) for value in raw_line_box)
        except (TypeError, ValueError):
            continue
        if width <= 0 or height <= 0:
            continue
        centre_x = x + width / 2
        centre_y = y + height / 2
        line_area = width * height
        candidates: list[int] = []
        for region_index, (_label, box) in enumerate(regions):
            region_x, region_y, region_width, region_height = box
            inside = (
                region_x <= centre_x <= region_x + region_width
                and region_y <= centre_y <= region_y + region_height
            )
            if not inside:
                continue
            intersection = max(
                0.0, min(x + width, region_x + region_width) - max(x, region_x)
            ) * max(0.0, min(y + height, region_y + region_height) - max(y, region_y))
            if intersection / line_area >= 0.60:
                candidates.append(region_index)
        if len(candidates) == 1:
            assigned[candidates[0]].append(line_index)

    blocks: list[dict[str, Any]] = []
    for (label, box), line_indexes in zip(regions, assigned, strict=True):
        if not line_indexes:
            continue
        run_start = previous = line_indexes[0]
        for line_index in line_indexes[1:]:
            if line_index != previous + 1:
                blocks.append(
                    {
                        "type": label,
                        "box": box,
                        "line_start": run_start,
                        "line_end": previous + 1,
                    }
                )
                run_start = line_index
            previous = line_index
        blocks.append(
            {"type": label, "box": box, "line_start": run_start, "line_end": previous + 1}
        )
    return blocks


def _normalized_box(raw_box: list[Any], region: dict[str, Any]) -> list[float]:
    """Convert a layout box into normalized ``[x, y, width, height]``.

    PP-Structure reports boxes as pixel ``[x1, y1, x2, y2]`` corners, not as an
    origin plus size. Treating that pair as width/height silently shrinks or
    grows every region, so the corner semantics are explicit here.
    """

    x1, y1, x2, y2 = (float(value) for value in raw_box)
    width = region.get("width")
    height = region.get("height")
    if isinstance(width, (int, float)) and isinstance(height, (int, float)):
        if width <= 0 or height <= 0:
            raise ValueError("layout region has non-positive page dimensions")
        return clamp_box(
            [
                x1 / width,
                y1 / height,
                (x2 - x1) / width,
                (y2 - y1) / height,
            ]
        )
    # No page dimensions to scale by: accept an already-normalized corner pair.
    if all(0.0 <= value <= 1.0 for value in (x1, y1, x2, y2)):
        return clamp_box([x1, y1, x2 - x1, y2 - y1])
    raise TypeError("layout region is missing page dimensions")


def _write_json_line(payload: dict[str, Any]) -> None:
    sys.stdout.buffer.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
    sys.stdout.buffer.flush()


def _build_paddle_ocr_instance(
    *,
    model_directories: Mapping[str, Path],
    device: str,
) -> Any:
    """Instantiate a warm in-process PaddleOCR pipeline bound to ``device``."""

    from paddleocr import PaddleOCR  # type: ignore[import-not-found]

    kwargs: dict[str, Any] = {
        "ocr_version": "PP-OCRv4",
        "use_doc_orientation_classify": False,
        "use_doc_unwarping": False,
        "use_textline_orientation": False,
        "return_word_box": True,
        "device": device,
    }
    detection = model_directories.get("PP-OCRv4_mobile_det")
    recognition = model_directories.get("PP-OCRv4_mobile_rec")
    if detection is not None:
        kwargs["text_detection_model_name"] = "PP-OCRv4_mobile_det"
        kwargs["text_detection_model_dir"] = str(detection)
    if recognition is not None:
        kwargs["text_recognition_model_name"] = "PP-OCRv4_mobile_rec"
        kwargs["text_recognition_model_dir"] = str(recognition)
    return PaddleOCR(**kwargs)


def _extract_raw_from_predict(results: Any) -> dict[str, Any]:
    """Convert a PaddleOCR 3.x ``predict()`` output into the raw JSON dict."""

    items = list(results) if results is not None else []
    if not items:
        return {"rec_texts": [], "rec_scores": [], "dt_polys": []}
    first = items[0]
    raw = getattr(first, "json", None)
    if callable(raw):
        raw = raw()
    if isinstance(raw, dict):
        inner = raw.get("res")
        if isinstance(inner, dict):
            return inner
        return raw
    if isinstance(first, dict):
        inner = first.get("res")
        if isinstance(inner, dict):
            return inner
        return first
    raise TypeError(f"unsupported PaddleOCR predict result type: {type(first).__name__}")


def _document_from_raw(raw: Any, image_path: str, page_index: int) -> dict[str, Any]:
    version = str(raw.get("version", "3.x")) if isinstance(raw, dict) else "3.x"
    lines = extract_lines(raw, image_size=_image_size(image_path))
    return result_document(
        "paddleocr",
        version,
        page_index,
        lines,
        blocks=_layout_blocks(raw, lines),
        direction=reported_direction(_engine_direction(raw)),
    )


def _run_persistent_server(model_directories: Mapping[str, Path], device: str) -> None:
    """Keep PaddleOCR warm in GPU/CPU memory across pages over UTF-8 JSONL stdio."""

    ocr = _build_paddle_ocr_instance(model_directories=model_directories, device=device)
    _write_json_line({"ready": True, "engine": "paddleocr", "device": device})
    for raw_line in sys.stdin.buffer:
        text = raw_line.decode("utf-8", errors="replace").strip()
        if not text:
            continue
        try:
            request = json.loads(text)
            if not isinstance(request, dict):
                raise TypeError("request must be a JSON object")
            if request.get("shutdown"):
                _write_json_line({"ok": True, "shutdown": True})
                break
            image = str(request["image"])
            page_index = int(request["page_index"])
            raw = _extract_raw_from_predict(ocr.predict(image))
            document = _document_from_raw(raw, image, page_index)
            _write_json_line({"ok": True, "document": document})
        except Exception as exc:  # noqa: BLE001 - isolate per-page errors in warm loop
            _write_json_line({"ok": False, "error": f"{type(exc).__name__}: {exc}"})


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--image")
    parser.add_argument("--page-index", type=int)
    parser.add_argument(
        "--serve",
        action="store_true",
        help="Keep the PaddleOCR model warm in memory and process JSONL requests on stdin.",
    )
    args = parser.parse_args()
    try:
        model_directories = locked_model_directories()
        device = detect_paddle_device()
        if args.serve:
            _run_persistent_server(model_directories, device)
            return
        if not args.image or args.page_index is None:
            parser.error("--image and --page-index are required unless --serve is set")
        with TemporaryDirectory(prefix="scribeforge-paddle-") as tmp:
            output_dir = Path(tmp)
            run_engine_command(
                (
                    *build_command(
                        args.image,
                        model_directories=model_directories,
                        device=device if device != "cpu" else None,
                    ),
                    "--save_path",
                    str(output_dir),
                )
            )
            result_path = output_dir / f"{Path(args.image).stem}_res.json"
            raw = json.loads(result_path.read_text(encoding="utf-8"))
        _write_json_line(_document_from_raw(raw, args.image, args.page_index))
    finally:
        release_windows_nvidia_dll_dirs()


if __name__ == "__main__":
    main()
