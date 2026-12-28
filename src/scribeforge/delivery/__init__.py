"""Local wireless book transfer, QR encoding, and OPDS 1.2 delivery (#319)."""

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
from scribeforge.delivery.web_ui import (
    build_opds_catalog_xml,
    extract_epub_cover_bytes,
    render_mobile_library_html,
)

__all__ = [
    "SUPPORTED_BOOK_EXTENSIONS",
    "BindAddressUnavailableError",
    "DownloadFailureRecord",
    "LanBookShareServer",
    "NetworkInterfaceCandidate",
    "PortInUseError",
    "PortPermissionError",
    "QrPayloadTooLongError",
    "ServerState",
    "ShareMode",
    "ShareSessionInfo",
    "SharedBookItem",
    "build_opds_catalog_xml",
    "classify_interface",
    "collect_bookshelf_items",
    "detect_lan_ip",
    "discover_network_interfaces",
    "encode_qr_matrix",
    "extract_epub_cover_bytes",
    "max_qr_payload_bytes",
    "media_type_for_path",
    "parse_byte_range",
    "redact_token",
    "render_mobile_library_html",
    "render_qr_svg",
    "select_advertised_interface",
]
