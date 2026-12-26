"""Differential FAT12 floppy synchronization service powered by ``tools.mkfat12_image.FAT12Image``.

Preserves guest-created and guest-edited user files (e.g. ``/HOME/*``, ``/SRC/*``,
``/ETC/*``, ``/NOTES.DAT``, ``/SETTINGS.CFG``) across Web IDE binary injections,
VM reloads, and full ``os-image.img`` rebuilds without requiring external ``mcopy``.
"""

from __future__ import annotations

import base64
import os
import tempfile
import threading
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple

from tools.mkfat12_image import (
    BYTES_PER_CLUSTER,
    FAT12Image,
    IMAGE_SIZE,
    normalize_guest_path,
)

DEFAULT_USER_PREFIXES: Tuple[str, ...] = (
    "/HOME",
    "/SRC",
    "/ETC",
    "/TMP",
    "/DATA",
    "/NOTES.DAT",
    "/SETTINGS.CFG",
    "/AUTOEXEC.SH",
    "/SYS.CFG",
    "/BACKUP.LAR",
)

_USER_ROOT_EXTENSIONS = (".DAT", ".TXT", ".TNS", ".TCSS", ".TML", ".SH", ".CFG", ".INI", ".LAR", ".MD")

_OVERLAY_LOCK = threading.RLock()
_CACHED_USER_OVERLAY: Dict[str, bytes] = {}


def canonicalize_fat_dest(fat_dest: str) -> str:
    """Convert ``::CALC.BIN``, ``CALC.BIN``, or ``/home/notes.dat`` to ``/CALC.BIN`` / ``/HOME/NOTES.DAT``."""
    cleaned = (fat_dest or "").strip()
    if cleaned.startswith("::"):
        cleaned = cleaned[2:]
    cleaned = cleaned.replace("\\", "/")
    if not cleaned.startswith("/"):
        cleaned = "/" + cleaned
    return normalize_guest_path(cleaned)


def get_cached_overlay() -> Dict[str, bytes]:
    """Return a shallow copy of the currently cached guest user overlay."""
    with _OVERLAY_LOCK:
        return dict(_CACHED_USER_OVERLAY)


def clear_cached_overlay() -> None:
    """Clear the cached guest user overlay (primarily for isolated test cases)."""
    with _OVERLAY_LOCK:
        _CACHED_USER_OVERLAY.clear()


def extract_guest_user_files(
    image_source: bytes | bytearray | memoryview | str | os.PathLike,
    include_prefixes: Sequence[str] = DEFAULT_USER_PREFIXES,
) -> Dict[str, bytes]:
    """Extract guest user files from a 1.44MB FAT12 image via ``FAT12Image.extract_user_files``."""
    if isinstance(image_source, (bytes, bytearray, memoryview)):
        img = FAT12Image.from_bytes(image_source)
    else:
        img = FAT12Image.from_file(image_source)

    extracted = img.extract_user_files(include_prefixes=include_prefixes)

    # Also preserve root-level non-system user data files (.DAT, .TXT, .SH, etc.)
    for entry in img.list_tree("/"):
        if entry.is_dir or entry.path in extracted:
            continue
        if "/" not in entry.path[1:] and entry.path.upper().endswith(_USER_ROOT_EXTENSIONS):
            extracted[entry.path] = img.read_file(entry.path)

    return extracted


def _load_or_init_image(image_path: str) -> FAT12Image:
    if os.path.isfile(image_path) and os.path.getsize(image_path) == IMAGE_SIZE:
        return FAT12Image.from_file(image_path)
    return FAT12Image()


def _atomic_save_image(img: FAT12Image, image_path: str) -> None:
    parent = os.path.dirname(os.path.abspath(image_path))
    os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".os_img_", suffix=".tmp", dir=parent)
    os.close(fd)
    try:
        img.save(tmp_path)
        os.replace(tmp_path, image_path)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def upsert_binary_into_image(
    image_path: str,
    fat_dest: str,
    data_bytes: bytes,
    *,
    preserve_prefixes: Sequence[str] = DEFAULT_USER_PREFIXES,
    extra_overlay: Optional[Mapping[str, bytes]] = None,
) -> Tuple[bool, str]:
    """Inject or update a compiled ``.BIN`` or config file in ``image_path`` via ``FAT12Image.upsert_file``.

    Automatically preserves guest user files both already on ``image_path`` and in the
    differential sync cache.
    """
    norm_dest = canonicalize_fat_dest(fat_dest)
    payload = bytes(data_bytes)

    with _OVERLAY_LOCK:
        img = _load_or_init_image(image_path)
        existing_user = img.extract_user_files(include_prefixes=preserve_prefixes)
        merged_overlay: Dict[str, bytes] = dict(_CACHED_USER_OVERLAY)
        merged_overlay.update(existing_user)
        if extra_overlay:
            for k, v in extra_overlay.items():
                merged_overlay[canonicalize_fat_dest(k)] = bytes(v)

        # If the caller is explicitly updating a user/config file (e.g. /SETTINGS.CFG), let new payload win
        merged_overlay.pop(norm_dest, None)
        if norm_dest in _CACHED_USER_OVERLAY:
            _CACHED_USER_OVERLAY[norm_dest] = payload

        img.upsert_file(norm_dest, payload)
        if merged_overlay:
            img.apply_overlay(merged_overlay)

        _atomic_save_image(img, image_path)

    return True, norm_dest


def decode_files_map_payload(raw_files: Mapping[str, Any]) -> Dict[str, bytes]:
    """Decode a JSON ``files`` mapping (UTF-8 strings or ``base64:...`` / dict objects) into bytes."""
    decoded: Dict[str, bytes] = {}
    for guest_path, raw_val in raw_files.items():
        norm_path = canonicalize_fat_dest(guest_path)
        if isinstance(raw_val, (bytes, bytearray, memoryview)):
            decoded[norm_path] = bytes(raw_val)
        elif isinstance(raw_val, dict):
            enc = str(raw_val.get("encoding") or "utf-8").lower()
            data_str = str(raw_val.get("data") or "")
            if enc == "base64":
                decoded[norm_path] = base64.b64decode(data_str)
            else:
                decoded[norm_path] = data_str.encode("utf-8")
        elif isinstance(raw_val, str):
            if raw_val.startswith("base64:"):
                decoded[norm_path] = base64.b64decode(raw_val[len("base64:") :])
            else:
                decoded[norm_path] = raw_val.encode("utf-8")
        else:
            raise ValueError(f"Unsupported file payload type for {guest_path!r}")
    return decoded


def sync_floppy_differential(
    target_image_path: str,
    *,
    guest_image_bytes: Optional[bytes] = None,
    files_map: Optional[Mapping[str, bytes]] = None,
    inject_binaries: Optional[Mapping[str, bytes]] = None,
    include_prefixes: Sequence[str] = DEFAULT_USER_PREFIXES,
    persist_cache: bool = True,
) -> Dict[str, Any]:
    """Extract guest user files from ``guest_image_bytes`` / ``files_map`` and apply onto ``target_image_path``."""
    extracted_from_guest: Dict[str, bytes] = {}
    if guest_image_bytes is not None:
        if len(guest_image_bytes) != IMAGE_SIZE:
            raise ValueError(
                f"Invalid FAT12 floppy size: expected {IMAGE_SIZE} bytes, got {len(guest_image_bytes)}"
            )
        extracted_from_guest = extract_guest_user_files(
            guest_image_bytes, include_prefixes=include_prefixes
        )

    normalized_map: Dict[str, bytes] = {}
    if files_map:
        for gpath, content in files_map.items():
            normalized_map[canonicalize_fat_dest(gpath)] = bytes(content)

    normalized_bins: Dict[str, bytes] = {}
    if inject_binaries:
        for bpath, bdata in inject_binaries.items():
            normalized_bins[canonicalize_fat_dest(bpath)] = bytes(bdata)

    with _OVERLAY_LOCK:
        target_img = _load_or_init_image(target_image_path)
        host_existing_user = target_img.extract_user_files(include_prefixes=include_prefixes)

        combined_overlay: Dict[str, bytes] = {}
        if persist_cache:
            combined_overlay.update(_CACHED_USER_OVERLAY)
        combined_overlay.update(host_existing_user)
        combined_overlay.update(extracted_from_guest)
        combined_overlay.update(normalized_map)

        if persist_cache:
            _CACHED_USER_OVERLAY.update(extracted_from_guest)
            _CACHED_USER_OVERLAY.update(normalized_map)

        # Inject any updated system/app binaries first, then re-apply user overlay on top
        for bin_dest, bin_bytes in sorted(normalized_bins.items()):
            target_img.upsert_file(bin_dest, bin_bytes)
            combined_overlay.pop(bin_dest, None)

        if combined_overlay:
            target_img.apply_overlay(combined_overlay)

        fsck_res = target_img.fsck()
        _atomic_save_image(target_img, target_image_path)

    return {
        "ok": True,
        "synced_files": sorted(combined_overlay.keys()),
        "synced_count": len(combined_overlay),
        "injected_binaries": sorted(normalized_bins.keys()),
        "fsck_ok": fsck_res.ok,
        "fsck_errors": list(fsck_res.errors),
        "free_bytes": target_img.free_clusters_count() * BYTES_PER_CLUSTER,
    }


def reapply_cached_overlay_to_image(image_path: str) -> int:
    """Re-apply cached guest user files onto a freshly rebuilt ``os-image.img``."""
    with _OVERLAY_LOCK:
        if not _CACHED_USER_OVERLAY or not os.path.isfile(image_path):
            return 0
        if os.path.getsize(image_path) != IMAGE_SIZE:
            return 0
        img = FAT12Image.from_file(image_path)
        img.apply_overlay(_CACHED_USER_OVERLAY)
        _atomic_save_image(img, image_path)
        return len(_CACHED_USER_OVERLAY)
