"""Commercial EPUB 3 archive structural and semantic quality auditor."""

from __future__ import annotations

import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path


class AuditSeverity(str, Enum):
    """Severity of an EPUB structural audit finding."""

    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


@dataclass(frozen=True)
class EpubAuditFinding:
    """Single EPUB packaging or content defect with remediation advice."""

    code: str
    severity: AuditSeverity
    path_in_epub: str
    message: str
    remediation: str

    def to_dict(self) -> dict[str, object]:
        return {
            "code": self.code,
            "severity": self.severity.value,
            "path_in_epub": self.path_in_epub,
            "message": self.message,
            "remediation": self.remediation,
        }


@dataclass(frozen=True)
class EpubAuditReport:
    """Complete EPUB 3 structural quality audit report."""

    epub_path: str
    is_valid: bool
    score: float
    epub_version: str
    title: str
    language: str
    spine_item_count: int
    manifest_item_count: int
    findings: tuple[EpubAuditFinding, ...]
    passed_checks: tuple[str, ...] = field(default_factory=tuple)

    @property
    def error_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == AuditSeverity.ERROR)

    @property
    def warning_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == AuditSeverity.WARNING)

    def to_dict(self) -> dict[str, object]:
        return {
            "epub_path": self.epub_path,
            "is_valid": self.is_valid,
            "score": round(self.score, 2),
            "epub_version": self.epub_version,
            "title": self.title,
            "language": self.language,
            "spine_item_count": self.spine_item_count,
            "manifest_item_count": self.manifest_item_count,
            "error_count": self.error_count,
            "warning_count": self.warning_count,
            "findings": [f.to_dict() for f in self.findings],
            "passed_checks": list(self.passed_checks),
        }


_HREF_ATTR_RE = re.compile(r"""(?:href|src)\s*=\s*["']([^"']+)["']""", re.IGNORECASE)
_ID_ATTR_RE = re.compile(r"""\bid\s*=\s*["']([^"']+)["']""", re.IGNORECASE)


def _strip_ns(tag: str) -> str:
    if "}" in tag:
        return tag.split("}", 1)[1]
    return tag


def _resolve_epub_rel_path(base_file: str, rel_href: str) -> str:
    clean_href = rel_href.split("#", 1)[0].split("?", 1)[0]
    if not clean_href:
        return base_file
    base_dir = posixpath.dirname(base_file)
    joined = posixpath.join(base_dir, clean_href) if base_dir else clean_href
    return posixpath.normpath(joined).lstrip("/")


def audit_epub_archive(epub_path: Path | str) -> EpubAuditReport:
    """Audit an EPUB archive for commercial distribution readiness."""
    path = Path(epub_path)
    findings: list[EpubAuditFinding] = []
    passed: list[str] = []

    if not path.exists() or not zipfile.is_zipfile(path):
        findings.append(
            EpubAuditFinding(
                code="INVALID_ZIP_ARCHIVE",
                severity=AuditSeverity.ERROR,
                path_in_epub="",
                message="File does not exist or is not a valid ZIP/EPUB container.",
                remediation="Re-export the EPUB archive and verify disk write completion.",
            )
        )
        return EpubAuditReport(
            epub_path=str(path),
            is_valid=False,
            score=0.0,
            epub_version="",
            title="",
            language="",
            spine_item_count=0,
            manifest_item_count=0,
            findings=tuple(findings),
            passed_checks=(),
        )

    epub_version = ""
    title = ""
    language = ""
    spine_count = 0
    manifest_count = 0

    with zipfile.ZipFile(path, "r") as zf:
        infos = zf.infolist()
        names = set(zf.namelist())

        if not infos or infos[0].filename != "mimetype":
            findings.append(
                EpubAuditFinding(
                    code="MIMETYPE_NOT_FIRST",
                    severity=AuditSeverity.ERROR,
                    path_in_epub="mimetype",
                    message="The 'mimetype' entry must be the very first file in the EPUB ZIP.",
                    remediation="Write 'mimetype' first with ZIP_STORED before all other entries.",
                )
            )
        else:
            mt_info = infos[0]
            mt_bytes = zf.read("mimetype")
            if mt_info.compress_type != zipfile.ZIP_STORED:
                findings.append(
                    EpubAuditFinding(
                        code="MIMETYPE_COMPRESSED",
                        severity=AuditSeverity.ERROR,
                        path_in_epub="mimetype",
                        message="The 'mimetype' entry must be stored uncompressed (ZIP_STORED).",
                        remediation="Use zipfile.ZIP_STORED when writing the mimetype entry.",
                    )
                )
            elif mt_bytes != b"application/epub+zip":
                findings.append(
                    EpubAuditFinding(
                        code="MIMETYPE_INVALID_CONTENT",
                        severity=AuditSeverity.ERROR,
                        path_in_epub="mimetype",
                        message=f"Unexpected mimetype content: {mt_bytes!r}.",
                        remediation="Set exact ASCII bytes 'application/epub+zip' without trailing newline.",
                    )
                )
            else:
                passed.append("mimetype_entry_valid")

        opf_path = ""
        if "META-INF/container.xml" not in names:
            findings.append(
                EpubAuditFinding(
                    code="MISSING_CONTAINER_XML",
                    severity=AuditSeverity.ERROR,
                    path_in_epub="META-INF/container.xml",
                    message="Missing required META-INF/container.xml.",
                    remediation="Include a valid OCF container.xml pointing to the OPF package.",
                )
            )
        else:
            try:
                container_root = ET.fromstring(zf.read("META-INF/container.xml"))
                for elem in container_root.iter():
                    if _strip_ns(elem.tag) == "rootfile" and elem.attrib.get("full-path"):
                        opf_path = elem.attrib["full-path"].lstrip("/")
                        break
                if not opf_path or opf_path not in names:
                    findings.append(
                        EpubAuditFinding(
                            code="MISSING_OPF_ROOTFILE",
                            severity=AuditSeverity.ERROR,
                            path_in_epub=opf_path or "META-INF/container.xml",
                            message=f"OPF rootfile {opf_path!r} referenced by container.xml is missing.",
                            remediation="Ensure the OPF package path matches container.xml full-path.",
                        )
                    )
                else:
                    passed.append("container_xml_valid")
            except ET.ParseError as exc:
                findings.append(
                    EpubAuditFinding(
                        code="MALFORMED_CONTAINER_XML",
                        severity=AuditSeverity.ERROR,
                        path_in_epub="META-INF/container.xml",
                        message=f"container.xml XML parse error: {exc}",
                        remediation="Fix XML syntax in META-INF/container.xml.",
                    )
                )

        manifest_by_id: dict[str, tuple[str, str, str]] = {}
        spine_ids: list[str] = []

        if opf_path and opf_path in names:
            try:
                opf_root = ET.fromstring(zf.read(opf_path))
                epub_version = opf_root.attrib.get("version", "")
                has_identifier = False
                has_modified = False

                for elem in opf_root.iter():
                    local = _strip_ns(elem.tag)
                    if local == "title" and (elem.text or "").strip():
                        title = (elem.text or "").strip()
                    elif local == "language" and (elem.text or "").strip():
                        language = (elem.text or "").strip()
                    elif local == "identifier" and (elem.text or "").strip():
                        has_identifier = True
                    elif local == "meta" and elem.attrib.get("property") == "dcterms:modified":
                        has_modified = bool((elem.text or "").strip())
                    elif local == "item":
                        item_id = elem.attrib.get("id", "")
                        href = elem.attrib.get("href", "")
                        media_type = elem.attrib.get("media-type", "")
                        props = elem.attrib.get("properties", "")
                        if item_id and href:
                            full_p = _resolve_epub_rel_path(opf_path, href)
                            manifest_by_id[item_id] = (full_p, media_type, props)
                    elif local == "itemref":
                        idref = elem.attrib.get("idref", "")
                        if idref:
                            spine_ids.append(idref)

                manifest_count = len(manifest_by_id)
                spine_count = len(spine_ids)

                if not title:
                    findings.append(
                        EpubAuditFinding(
                            code="OPF_MISSING_TITLE",
                            severity=AuditSeverity.ERROR,
                            path_in_epub=opf_path,
                            message="OPF metadata is missing required dc:title.",
                            remediation="Add a non-empty <dc:title> element.",
                        )
                    )
                if not language:
                    findings.append(
                        EpubAuditFinding(
                            code="OPF_MISSING_LANGUAGE",
                            severity=AuditSeverity.ERROR,
                            path_in_epub=opf_path,
                            message="OPF metadata is missing required dc:language.",
                            remediation="Add a valid BCP-47 <dc:language>.",
                        )
                    )
                if not has_identifier:
                    findings.append(
                        EpubAuditFinding(
                            code="OPF_MISSING_IDENTIFIER",
                            severity=AuditSeverity.ERROR,
                            path_in_epub=opf_path,
                            message="OPF metadata is missing required dc:identifier.",
                            remediation="Add a unique <dc:identifier>.",
                        )
                    )
                if epub_version.startswith("3") and not has_modified:
                    findings.append(
                        EpubAuditFinding(
                            code="OPF_MISSING_MODIFIED",
                            severity=AuditSeverity.WARNING,
                            path_in_epub=opf_path,
                            message="EPUB 3 package should declare <meta property='dcterms:modified'>.",
                            remediation="Include UTC timestamp in dcterms:modified metadata.",
                        )
                    )
                if epub_version.startswith("3") and not any(
                    "nav" in props.split() for _, _, props in manifest_by_id.values()
                ):
                    findings.append(
                        EpubAuditFinding(
                            code="OPF_MISSING_NAV_DOCUMENT",
                            severity=AuditSeverity.ERROR,
                            path_in_epub=opf_path,
                            message="EPUB 3 requires one manifest item with properties='nav'.",
                            remediation="Include an EPUB 3 Navigation Document with properties='nav'.",
                        )
                    )

                missing_manifest = 0
                for item_id, (full_p, _, _) in manifest_by_id.items():
                    if full_p not in names:
                        missing_manifest += 1
                        findings.append(
                            EpubAuditFinding(
                                code="MANIFEST_FILE_MISSING",
                                severity=AuditSeverity.ERROR,
                                path_in_epub=full_p,
                                message=f"Manifest item {item_id!r} points to missing archive file {full_p!r}.",
                                remediation="Ensure every manifest href is packaged in the EPUB ZIP.",
                            )
                        )
                if missing_manifest == 0 and manifest_count > 0:
                    passed.append("manifest_files_complete")

                for idref in spine_ids:
                    if idref not in manifest_by_id:
                        findings.append(
                            EpubAuditFinding(
                                code="SPINE_DANGLING_IDREF",
                                severity=AuditSeverity.ERROR,
                                path_in_epub=opf_path,
                                message=f"Spine idref {idref!r} does not exist in manifest.",
                                remediation="Align spine <itemref idref='...'> with manifest IDs.",
                            )
                        )
                if spine_count == 0:
                    findings.append(
                        EpubAuditFinding(
                            code="EMPTY_SPINE",
                            severity=AuditSeverity.ERROR,
                            path_in_epub=opf_path,
                            message="OPF spine contains zero reading-order documents.",
                            remediation="Add at least one XHTML content document to the spine.",
                        )
                    )
                else:
                    passed.append("spine_integrity_valid")

                ids_by_file: dict[str, set[str]] = {}
                links_to_check: list[tuple[str, str]] = []
                xhtml_errors = 0
                for full_p, media_type, _ in manifest_by_id.values():
                    if full_p not in names:
                        continue
                    if "xhtml" not in media_type and not full_p.endswith((".xhtml", ".html")):
                        continue
                    raw_text = zf.read(full_p).decode("utf-8", errors="replace")
                    try:
                        ET.fromstring(raw_text)
                    except ET.ParseError as exc:
                        xhtml_errors += 1
                        findings.append(
                            EpubAuditFinding(
                                code="MALFORMED_XHTML",
                                severity=AuditSeverity.ERROR,
                                path_in_epub=full_p,
                                message=f"XHTML parse error: {exc}",
                                remediation="Ensure strict XML well-formedness.",
                            )
                        )
                    ids_by_file[full_p] = set(_ID_ATTR_RE.findall(raw_text))
                    for href in _HREF_ATTR_RE.findall(raw_text):
                        if href.startswith(("http://", "https://", "mailto:", "data:")):
                            continue
                        links_to_check.append((full_p, href))

                if xhtml_errors == 0 and ids_by_file:
                    passed.append("xhtml_well_formed")

                broken_links = 0
                for src_file, href in links_to_check:
                    target_file = _resolve_epub_rel_path(src_file, href)
                    frag = href.split("#", 1)[1] if "#" in href else ""
                    if target_file not in names:
                        broken_links += 1
                        findings.append(
                            EpubAuditFinding(
                                code="BROKEN_INTERNAL_LINK",
                                severity=AuditSeverity.ERROR,
                                path_in_epub=src_file,
                                message=f"Link {href!r} resolves to missing file {target_file!r}.",
                                remediation="Fix relative href or include the referenced asset.",
                            )
                        )
                    elif (
                        frag and target_file in ids_by_file and frag not in ids_by_file[target_file]
                    ):
                        broken_links += 1
                        findings.append(
                            EpubAuditFinding(
                                code="BROKEN_INTERNAL_ANCHOR",
                                severity=AuditSeverity.WARNING,
                                path_in_epub=src_file,
                                message=f"Anchor '#{frag}' in {href!r} not found in {target_file!r}.",
                                remediation="Verify matching id attribute on target heading or footnote.",
                            )
                        )
                if broken_links == 0 and links_to_check:
                    passed.append("internal_links_and_anchors_valid")

            except ET.ParseError as exc:
                findings.append(
                    EpubAuditFinding(
                        code="MALFORMED_OPF_XML",
                        severity=AuditSeverity.ERROR,
                        path_in_epub=opf_path,
                        message=f"OPF XML parse error: {exc}",
                        remediation="Fix XML syntax in the OPF package file.",
                    )
                )

    err_n = sum(1 for f in findings if f.severity == AuditSeverity.ERROR)
    warn_n = sum(1 for f in findings if f.severity == AuditSeverity.WARNING)
    score = max(0.0, min(100.0, 100.0 - err_n * 18.0 - warn_n * 5.0))
    return EpubAuditReport(
        epub_path=str(path),
        is_valid=(err_n == 0),
        score=score,
        epub_version=epub_version,
        title=title,
        language=language,
        spine_item_count=spine_count,
        manifest_item_count=manifest_count,
        findings=tuple(findings),
        passed_checks=tuple(passed),
    )
