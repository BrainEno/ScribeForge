"""Local wireless book transfer, QR encoding, and OPDS 1.2 delivery (#319)."""

from scribeforge.delivery.epub_metadata import (
    EpubOpfMetadata,
    extract_epub_metadata,
)
from scribeforge.delivery.firewall_diagnostics import (
    FirewallDiagnosticReport,
    build_allow_port_powershell_command,
    inspect_windows_firewall_for_port,
)
from scribeforge.delivery.lan_server import (
    SUPPORTED_BOOK_EXTENSIONS,
    BindAddressUnavailableError,
    DownloadFailureRecord,
    LanBookShareServer,
    PortInUseError,
    PortPermissionError,
    ServerState,
    SharedBookItem,
    ShareMode,
    ShareSessionInfo,
    collect_bookshelf_items,
    detect_lan_ip,
    media_type_for_path,
    parse_byte_range,
    redact_token,
)
from scribeforge.delivery.network import (
    NetworkInterfaceCandidate,
    classify_interface,
    discover_network_interfaces,
    select_advertised_interface,
)
from scribeforge.delivery.qr import (
    QrPayloadTooLongError,
    encode_qr_matrix,
    max_qr_payload_bytes,
    render_qr_svg,
)
from scribeforge.delivery.sfbundle import (
    BundleExportReport,
    BundleIntegrityError,
    BundleMetadata,
    BundleVerificationReport,
    RestoredBundle,
    export_sfbundle,
    restore_sfbundle,
    verify_sfbundle,
)
from scribeforge.delivery.web_ui import (
    build_opds_catalog_xml,
    extract_epub_cover_bytes,
    render_mobile_library_html,
)

__all__ = [
    "SUPPORTED_BOOK_EXTENSIONS",
    "BindAddressUnavailableError",
    "BundleExportReport",
    "BundleIntegrityError",
    "BundleMetadata",
    "BundleVerificationReport",
    "DownloadFailureRecord",
    "EpubOpfMetadata",
    "FirewallDiagnosticReport",
    "LanBookShareServer",
    "NetworkInterfaceCandidate",
    "PortInUseError",
    "PortPermissionError",
    "QrPayloadTooLongError",
    "RestoredBundle",
    "ServerState",
    "ShareMode",
    "ShareSessionInfo",
    "SharedBookItem",
    "build_allow_port_powershell_command",
    "build_opds_catalog_xml",
    "classify_interface",
    "collect_bookshelf_items",
    "detect_lan_ip",
    "discover_network_interfaces",
    "encode_qr_matrix",
    "export_sfbundle",
    "extract_epub_cover_bytes",
    "extract_epub_metadata",
    "inspect_windows_firewall_for_port",
    "max_qr_payload_bytes",
    "media_type_for_path",
    "parse_byte_range",
    "redact_token",
    "render_mobile_library_html",
    "render_qr_svg",
    "restore_sfbundle",
    "select_advertised_interface",
    "verify_sfbundle",
]
