"""Local HTTP/1.0-compatible LamaOS Package (``.LPK``) & LamaNet Hypertext (``.TML``) Repository."""

from __future__ import annotations

import os
import re
import struct
from typing import Dict, List, Optional, Tuple

from flask import Response, abort

LPK_MAGIC: bytes = b"LPK1"
LPK_VERSION: int = 1
# 24-byte deterministic binary header:
#   0..4   magic      = b"LPK1"
#   4      version    = uint8 (1)
#   5      flags      = uint8 (0)
#   6..8   crc16      = uint16 LE (CRC-16/CCITT-FALSE of payload)
#   8..12  size       = uint32 LE (payload byte length)
#   12..24 target_83  = 12-byte null-padded ASCII 8.3 filename (e.g. b"CALC.BIN\x00...")
LPK_HEADER_STRUCT = struct.Struct("<4sBBHI12s")

DEFAULT_PKG_CATALOG: Tuple[Tuple[str, str], ...] = (
    ("GUI", "LamaOS Graphical Desktop Shell"),
    ("EXPLORER", "FAT12 Graphical File Manager"),
    ("SYSMON", "Kernel Telemetry & Task Monitor"),
    ("CALC", "Scientific, HEX & IPC Calculator"),
    ("EDITOR", "Code & Text Editor"),
    ("PAINT", "VGA Mode 13h Pixel Studio"),
    ("SYNTH", "PIT/FM Sound Synthesizer"),
    ("BROWSER", "LamaNet Hypertext .TML Browser"),
    ("PKG", "LamaPkg Package Manager"),
    ("TETRIS", "Falling Blocks Arcade"),
    ("SNAKE", "HyperSnake Grid Game"),
    ("CHESS", "Minimax Chess Engine"),
    ("IDE", "Self-Hosting LamaStudio IDE"),
    ("TLCC", "Self-Hosting TensorLang Compiler"),
)

_SAFE_PKG_RE = re.compile(r"^[A-Za-z0-9_-]{1,16}$")

_BUILT_IN_TML_PAGES: Dict[str, str] = {
    "index.tml": (
        "<h1>Welcome to LamaNet</h1>\n"
        "<p>LamaOS Local Hypertext &amp; Package Repository (HTTP/1.0 Ready)</p>\n"
        "<h2>Quick Links</h2>\n"
        "<ul>\n"
        '  <li><a href="/repo/REPO.IDX">Package Index (REPO.IDX)</a></li>\n'
        '  <li><a href="/repo/docs.tml">LamaOS Kernel &amp; Syscall Guide</a></li>\n'
        '  <li><a href="/repo/packages.tml">Available .LPK Applications</a></li>\n'
        "</ul>\n"
        "<p>Use <b>PKG.BIN</b> to install <code>.LPK</code> packages or <b>BROWSER.BIN</b> to browse LamaNet.</p>\n"
    ),
    "docs.tml": (
        "<h1>LamaOS Architecture Overview</h1>\n"
        "<p>16-bit x86 Real-Mode Operating System written in Pythonic TensorLang (.tns).</p>\n"
        "<ul>\n"
        "  <li>Kernel Segment: 0x1000 | User Arena: 0x3000..0x7FFF</li>\n"
        "  <li>Filesystem: Deterministic 1.44MB FAT12 Floppy</li>\n"
        "  <li>Syscall ABI: INT 0x80 + Serial Debug on COM1 (0x3F8)</li>\n"
        "</ul>\n"
        '<p><a href="/repo/index.tml">Back to Welcome to LamaNet</a></p>\n'
    ),
    "packages.tml": (
        "<h1>LamaPkg Official Repository</h1>\n"
        "<p>All packages carry a verified LPK1 header and 16-bit CRC-CCITT checksum.</p>\n"
        "<ul>\n"
        '  <li><a href="/repo/CALC.LPK">CALC.LPK - Calculator</a></li>\n'
        '  <li><a href="/repo/EDITOR.LPK">EDITOR.LPK - Text Editor</a></li>\n'
        '  <li><a href="/repo/BROWSER.LPK">BROWSER.LPK - LamaNet Browser</a></li>\n'
        "</ul>\n"
        '<p><a href="/repo/index.tml">Back to Home</a></p>\n'
    ),
}


def crc16_ccitt(data: bytes, poly: int = 0x1021, init: int = 0xFFFF) -> int:
    """Compute deterministic 16-bit CRC-CCITT-FALSE over ``data``."""
    crc = init & 0xFFFF
    for byte in data:
        crc ^= (byte & 0xFF) << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ poly) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return crc & 0xFFFF


def build_lpk_package(pkg_stem: str, payload: bytes, *, version: int = LPK_VERSION) -> bytes:
    """Wrap a ``.BIN`` binary into a valid ``LPK1`` package with CRC16 checksum."""
    clean_stem = pkg_stem.strip().upper()
    if clean_stem.endswith(".LPK"):
        clean_stem = clean_stem[:-4]
    if clean_stem.endswith(".BIN"):
        clean_stem = clean_stem[:-4]
    if not _SAFE_PKG_RE.match(clean_stem):
        raise ValueError(f"Invalid package identifier: {pkg_stem!r}")

    target_name = f"{clean_stem[:8]}.BIN".encode("ascii")[:12].ljust(12, b"\x00")
    raw_payload = bytes(payload)
    checksum = crc16_ccitt(raw_payload)
    header = LPK_HEADER_STRUCT.pack(
        LPK_MAGIC,
        version & 0xFF,
        0,
        checksum,
        len(raw_payload),
        target_name,
    )
    return header + raw_payload


def parse_lpk_package(lpk_bytes: bytes) -> Dict[str, object]:
    """Parse and verify an ``LPK1`` package archive (raises ``ValueError`` if corrupt)."""
    if len(lpk_bytes) < LPK_HEADER_STRUCT.size:
        raise ValueError("LPK package truncated before 24-byte LPK1 header")
    magic, version, flags, expected_crc, payload_size, raw_target = LPK_HEADER_STRUCT.unpack_from(
        lpk_bytes, 0
    )
    if magic != LPK_MAGIC:
        raise ValueError(f"Invalid LPK magic: expected {LPK_MAGIC!r}, got {magic!r}")
    payload = lpk_bytes[LPK_HEADER_STRUCT.size :]
    if len(payload) != payload_size:
        raise ValueError(
            f"LPK payload size mismatch: header={payload_size}, actual={len(payload)}"
        )
    actual_crc = crc16_ccitt(payload)
    if actual_crc != expected_crc:
        raise ValueError(
            f"LPK CRC16 mismatch: header=0x{expected_crc:04X}, actual=0x{actual_crc:04X}"
        )
    target_str = raw_target.split(b"\x00", 1)[0].decode("ascii", errors="replace")
    return {
        "magic": magic.decode("ascii"),
        "version": version,
        "flags": flags,
        "crc16": expected_crc,
        "size": payload_size,
        "target_name": target_str,
        "payload": payload,
    }


def _find_binary_payload(root_dir: str, pkg_stem: str) -> bytes:
    """Locate compiled ``<pkg>.bin`` in ``build/bin`` or ``lama_os/programs``, or return a clean 16-bit stub."""
    lower = pkg_stem.lower()
    candidates = [
        os.path.join(root_dir, "build", "bin", f"{lower}.bin"),
        os.path.join(root_dir, "lama_os", "programs", lower, f"{lower}.bin"),
        os.path.join(root_dir, "lama_os", "programs", f"{lower}.bin"),
    ]
    for path in candidates:
        if os.path.isfile(path):
            try:
                with open(path, "rb") as fh:
                    data = fh.read()
                if data:
                    return data
            except OSError:
                pass
    # Deterministic minimal 16-bit x86 real-mode stub (xor ax, ax; retf) when not yet built
    return b"\x31\xC0\xCB" + f"LPK:{pkg_stem.upper()}".encode("ascii")


def collect_repo_entries(root_dir: str) -> List[Dict[str, object]]:
    """Collect available package metadata for ``/repo/REPO.IDX``."""
    desc_map = {name: desc for name, desc in DEFAULT_PKG_CATALOG}
    stems = [name for name, _ in DEFAULT_PKG_CATALOG]

    build_bin_dir = os.path.join(root_dir, "build", "bin")
    if os.path.isdir(build_bin_dir):
        for fn in sorted(os.listdir(build_bin_dir)):
            if fn.lower().endswith(".bin"):
                stem = os.path.splitext(fn)[0].upper()
                if stem != "KERNEL" and _SAFE_PKG_RE.match(stem) and len(stem) <= 8 and stem not in desc_map:
                    desc_map[stem] = f"LamaOS Application ({stem}.BIN)"
                    stems.append(stem)

    entries: List[Dict[str, object]] = []
    for stem in stems:
        payload = _find_binary_payload(root_dir, stem)
        checksum = crc16_ccitt(payload)
        lpk_size = LPK_HEADER_STRUCT.size + len(payload)
        entries.append(
            {
                "name": stem,
                "target": f"{stem}.BIN",
                "version": "1.0",
                "bin_size": len(payload),
                "lpk_size": lpk_size,
                "crc16": f"{checksum:04X}",
                "url": f"/repo/{stem}.LPK",
                "description": desc_map[stem],
            }
        )
    return entries


def build_repo_index_text(root_dir: str) -> str:
    """Format ``/repo/REPO.IDX`` text index consumable by LamaOS ``PKG.BIN`` over HTTP/1.0."""
    lines = ["# LPK1 LamaOS Package Repository Index v1"]
    for item in collect_repo_entries(root_dir):
        lines.append(
            f"{item['name']}|{item['version']}|{item['bin_size']}|{item['crc16']}|{item['url']}|{item['description']}"
        )
    return "\n".join(lines) + "\n"


def get_tml_page(root_dir: str, page_name: str = "index.tml") -> Optional[str]:
    """Return `.TML` hypertext content for ``/repo/<page>.tml``."""
    clean = (page_name or "index.tml").strip()
    if "/" in clean or "\\" in clean or ".." in clean or not clean.lower().endswith(".tml"):
        return None
    key = clean.lower()
    host_tml = os.path.join(root_dir, "lama_os", "tml", key)
    if os.path.isfile(host_tml):
        with open(host_tml, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read()
    return _BUILT_IN_TML_PAGES.get(key)


def _http10_response(body: bytes, content_type: str) -> Response:
    return Response(
        body,
        status=200,
        headers={
            "Content-Type": content_type,
            "Content-Length": str(len(body)),
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
        },
    )


def register_pkg_repo_routes(app, root_dir: str) -> None:
    """Register `/repo/REPO.IDX`, `/repo/<pkg>.LPK`, and `/repo/index.tml` on ``app``."""

    @app.route("/repo/REPO.IDX", methods=["GET"])
    @app.route("/repo/repo.idx", methods=["GET"])
    def serve_repo_index():
        body = build_repo_index_text(root_dir).encode("utf-8")
        return _http10_response(body, "text/plain; charset=utf-8")

    @app.route("/repo/index.tml", methods=["GET"])
    def serve_repo_index_tml():
        tml = get_tml_page(root_dir, "index.tml") or _BUILT_IN_TML_PAGES["index.tml"]
        return _http10_response(tml.encode("utf-8"), "text/tml; charset=utf-8")

    @app.route("/repo/<string:filename>", methods=["GET"])
    def serve_repo_artifact(filename: str):
        if "/" in filename or "\\" in filename or ".." in filename or "\x00" in filename:
            abort(403)
        upper = filename.upper()
        if upper.endswith(".LPK"):
            stem = upper[:-4]
            if not _SAFE_PKG_RE.match(stem) or len(stem) > 8:
                abort(404)
            payload = _find_binary_payload(root_dir, stem)
            lpk_blob = build_lpk_package(stem, payload)
            return _http10_response(lpk_blob, "application/x-lama-lpk")
        if filename.lower().endswith(".tml"):
            tml = get_tml_page(root_dir, filename)
            if tml is None:
                abort(404)
            return _http10_response(tml.encode("utf-8"), "text/tml; charset=utf-8")
        abort(404)
