#!/usr/bin/env python3
"""Deterministic pure-Python FAT12 1.44MB floppy image builder, sync engine, and fsck validator.

Matches ``lama_os/bootloader/boot.asm`` BPB parameters bit-for-bit with zero external
``mtools`` or ``mkfs.fat`` dependencies.
"""

from __future__ import annotations

import argparse
import struct
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple, Union

# ==============================================================================
# Canonical 1.44MB Floppy Geometry & BPB Constants (matches boot.asm 100%)
# ==============================================================================

OEM_NAME: bytes = b"MYOS    "
BYTES_PER_SECTOR: int = 512
SECTORS_PER_CLUSTER: int = 1
BYTES_PER_CLUSTER: int = BYTES_PER_SECTOR * SECTORS_PER_CLUSTER
RESERVED_SECTORS: int = 1
NUM_FATS: int = 2
ROOT_ENTRIES: int = 224
TOTAL_SECTORS: int = 2880
IMAGE_SIZE: int = TOTAL_SECTORS * BYTES_PER_SECTOR  # 1,474,560 bytes
MEDIA_DESCRIPTOR: int = 0xF0
SECTORS_PER_FAT: int = 9
SECTORS_PER_TRACK: int = 18
NUM_HEADS: int = 2
HIDDEN_SECTORS: int = 0
LARGE_SECTORS: int = 0

EBS_DRIVE_NUMBER: int = 0x00
EBS_RESERVED: int = 0x00
EBS_SIGNATURE: int = 0x29
EBS_VOLUME_ID: int = 0x12345678
EBS_VOLUME_LABEL: bytes = b"MYOS       "
EBS_FILESYSTEM: bytes = b"FAT12   "
BOOT_SIGNATURE: bytes = b"\x55\xAA"

# Sector (LBA) layout
FAT1_START_LBA: int = RESERVED_SECTORS  # LBA 1..9
FAT2_START_LBA: int = FAT1_START_LBA + SECTORS_PER_FAT  # LBA 10..18
ROOT_START_LBA: int = FAT1_START_LBA + NUM_FATS * SECTORS_PER_FAT  # LBA 19..32
DIR_ENTRY_SIZE: int = 32
ROOT_DIR_BYTES: int = ROOT_ENTRIES * DIR_ENTRY_SIZE  # 7,168 bytes
ROOT_DIR_SECTORS: int = (ROOT_DIR_BYTES + BYTES_PER_SECTOR - 1) // BYTES_PER_SECTOR  # 14 sectors
DATA_START_LBA: int = ROOT_START_LBA + ROOT_DIR_SECTORS  # LBA 33 (1 + 18 + 14)
DATA_CLUSTERS: int = TOTAL_SECTORS - DATA_START_LBA  # 2,847 clusters

FAT_BYTES: int = SECTORS_PER_FAT * BYTES_PER_SECTOR  # 4,608 bytes
FAT1_OFFSET: int = FAT1_START_LBA * BYTES_PER_SECTOR
FAT2_OFFSET: int = FAT2_START_LBA * BYTES_PER_SECTOR
ROOT_OFFSET: int = ROOT_START_LBA * BYTES_PER_SECTOR
DATA_OFFSET: int = DATA_START_LBA * BYTES_PER_SECTOR

MIN_CLUSTER: int = 2
MAX_CLUSTER: int = MIN_CLUSTER + DATA_CLUSTERS - 1  # 2848
MAX_FAT12_SLOTS: int = (FAT_BYTES * 2) // 3  # 3072 entries in 9-sector FAT12
ENTRIES_PER_CLUSTER: int = BYTES_PER_CLUSTER // DIR_ENTRY_SIZE  # 16 entries per 512B cluster

# FAT12 entry values
FAT12_FREE: int = 0x000
FAT12_BAD: int = 0xFF7
FAT12_EOF_MIN: int = 0xFF8
FAT12_EOF: int = 0xFFF

# Directory entry attributes
ATTR_READ_ONLY: int = 0x01
ATTR_HIDDEN: int = 0x02
ATTR_SYSTEM: int = 0x04
ATTR_VOLUME_ID: int = 0x08
ATTR_DIRECTORY: int = 0x10
ATTR_ARCHIVE: int = 0x20
ATTR_LFN: int = 0x0F

ENTRY_END: int = 0x00
ENTRY_DELETED: int = 0xE5

DOT_RAW_NAME: bytes = b".          "
DOTDOT_RAW_NAME: bytes = b"..         "

# Deterministic default timestamp: 2026-01-01 00:00:00
DEFAULT_TIMESTAMP: Tuple[int, int, int, int, int, int] = (2026, 1, 1, 0, 0, 0)

# Allowed punctuation in strict 8.3 FAT short names (per Microsoft FAT specification)
_ALLOWED_83_SPECIAL: Set[str] = set("!#$%&'()-@^_`{}~")


# ==============================================================================
# Helper Functions: DOS Timestamps, 8.3 Names, Paths, Default Boot Sector
# ==============================================================================


def pack_dos_date(year: int, month: int, day: int) -> int:
    """Pack (year, month, day) into a 16-bit MS-DOS FAT date integer."""
    if not (1980 <= year <= 2107):
        raise ValueError(f"DOS date year must be in 1980..2107, got {year}")
    if not (1 <= month <= 12):
        raise ValueError(f"DOS date month must be in 1..12, got {month}")
    if not (1 <= day <= 31):
        raise ValueError(f"DOS date day must be in 1..31, got {day}")
    return ((year - 1980) << 9) | (month << 5) | day


def unpack_dos_date(dos_date: int) -> Tuple[int, int, int]:
    """Unpack a 16-bit MS-DOS FAT date integer into (year, month, day)."""
    year = 1980 + ((dos_date >> 9) & 0x7F)
    month = (dos_date >> 5) & 0x0F
    day = dos_date & 0x1F
    return (year, max(1, month), max(1, day))


def pack_dos_time(hour: int, minute: int, second: int) -> int:
    """Pack (hour, minute, second) into a 16-bit MS-DOS FAT time integer (2-second resolution)."""
    if not (0 <= hour <= 23):
        raise ValueError(f"DOS time hour must be in 0..23, got {hour}")
    if not (0 <= minute <= 59):
        raise ValueError(f"DOS time minute must be in 0..59, got {minute}")
    if not (0 <= second <= 59):
        raise ValueError(f"DOS time second must be in 0..59, got {second}")
    return (hour << 11) | (minute << 5) | (second // 2)


def unpack_dos_time(dos_time: int) -> Tuple[int, int, int]:
    """Unpack a 16-bit MS-DOS FAT time integer into (hour, minute, second)."""
    hour = (dos_time >> 11) & 0x1F
    minute = (dos_time >> 5) & 0x3F
    second = (dos_time & 0x1F) * 2
    return (hour, minute, second)


def _is_valid_83_char(ch: str) -> bool:
    return ("A" <= ch <= "Z") or ("0" <= ch <= "9") or (ch in _ALLOWED_83_SPECIAL)


def validate_and_encode_83_name(component: str) -> bytes:
    """Validate and convert a path component into a canonical 11-byte uppercase 8.3 name."""
    if not component or component in (".", ".."):
        raise ValueError(f"Invalid FAT12 8.3 name: {component!r}")
    if " " in component or "\t" in component:
        raise ValueError(f"Spaces/whitespace not allowed in strict 8.3 name: {component!r}")

    upper = component.upper()
    if "." in upper:
        parts = upper.split(".")
        if len(parts) != 2:
            raise ValueError(f"Multiple dots not allowed in strict 8.3 name: {component!r}")
        stem, ext = parts
        if not stem or not ext:
            raise ValueError(f"Empty stem or extension in strict 8.3 name: {component!r}")
    else:
        stem, ext = upper, ""

    if len(stem) > 8:
        raise ValueError(f"8.3 stem exceeds 8 characters ({len(stem)}): {component!r}")
    if len(ext) > 3:
        raise ValueError(f"8.3 extension exceeds 3 characters ({len(ext)}): {component!r}")

    for ch in stem:
        if not _is_valid_83_char(ch):
            raise ValueError(f"Forbidden character {ch!r} in 8.3 name: {component!r}")
    for ch in ext:
        if not _is_valid_83_char(ch):
            raise ValueError(f"Forbidden character {ch!r} in 8.3 extension: {component!r}")

    return stem.ljust(8, " ").encode("ascii") + ext.ljust(3, " ").encode("ascii")


def decode_83_name(raw11: bytes) -> str:
    """Decode an 11-byte FAT directory short name into uppercase 'STEM.EXT' or 'STEM'."""
    if raw11 == DOT_RAW_NAME:
        return "."
    if raw11 == DOTDOT_RAW_NAME:
        return ".."
    first = raw11[0]
    stem_bytes = (bytes([0xE5]) + raw11[1:8]) if first == 0x05 else raw11[0:8]
    stem = stem_bytes.decode("ascii", errors="replace").rstrip(" ")
    ext = raw11[8:11].decode("ascii", errors="replace").rstrip(" ")
    return f"{stem}.{ext}" if ext else stem


def normalize_guest_path(guest_path: str) -> str:
    """Normalize a guest path to canonical uppercase leading-slash form (e.g. '/ETC/REPO')."""
    if not isinstance(guest_path, str):
        raise ValueError(f"Guest path must be a str, got {type(guest_path).__name__}")
    raw = guest_path.strip().replace("\\", "/")
    if not raw or raw == "/":
        return "/"
    raw_parts = [p for p in raw.split("/") if p != ""]
    if not raw_parts:
        return "/"
    norm_parts: List[str] = []
    for part in raw_parts:
        if part in (".", ".."):
            raise ValueError(f"Relative segments '.'/'..' disallowed in guest path: {guest_path!r}")
        raw11 = validate_and_encode_83_name(part)
        norm_parts.append(decode_83_name(raw11))
    return "/" + "/".join(norm_parts)


def build_default_boot_sector() -> bytes:
    """Construct a 512-byte sector 0 with exact BPB matching ``lama_os/bootloader/boot.asm``."""
    sector = bytearray(BYTES_PER_SECTOR)
    # 0..2: jmp short 0x3E; nop
    sector[0:3] = b"\xEB\x3C\x90"
    # 3..10: OEM Name
    sector[3:11] = OEM_NAME
    # 11..35: Standard FAT12 BPB
    struct.pack_into(
        "<HBHBHHBHHHII",
        sector,
        11,
        BYTES_PER_SECTOR,
        SECTORS_PER_CLUSTER,
        RESERVED_SECTORS,
        NUM_FATS,
        ROOT_ENTRIES,
        TOTAL_SECTORS,
        MEDIA_DESCRIPTOR,
        SECTORS_PER_FAT,
        SECTORS_PER_TRACK,
        NUM_HEADS,
        HIDDEN_SECTORS,
        LARGE_SECTORS,
    )
    # 36..61: Extended BPB
    struct.pack_into(
        "<BBBI11s8s",
        sector,
        36,
        EBS_DRIVE_NUMBER,
        EBS_RESERVED,
        EBS_SIGNATURE,
        EBS_VOLUME_ID,
        EBS_VOLUME_LABEL,
        EBS_FILESYSTEM,
    )
    # 62..64: minimal cli; hlt; jmp $-2 stub when no bootloader binary injected yet
    sector[62:66] = b"\xFA\xF4\xEB\xFD"
    # 510..511: Boot signature 0x55, 0xAA
    sector[510:512] = BOOT_SIGNATURE
    return bytes(sector)


# ==============================================================================
# Data Structures
# ==============================================================================


@dataclass(frozen=True)
class FAT12EntryInfo:
    """Metadata describing a directory or file entry inside a FAT12 image."""

    path: str
    name: str
    is_dir: bool
    size: int
    first_cluster: int
    cluster_count: int
    attr: int
    modified: Tuple[int, int, int, int, int, int]


@dataclass
class FsckResult:
    """Result of running ``fsck()`` on a FAT12 floppy image."""

    ok: bool
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    used_clusters: int = 0
    total_clusters: int = DATA_CLUSTERS
    lfn_entries: int = 0

    def __bool__(self) -> bool:
        return self.ok


@dataclass
class _DirSlotRef:
    """Internal pointer to a 32-byte directory entry slot in the image buffer."""

    byte_offset: int
    raw_name: bytes
    attr: int
    first_cluster: int
    size: int
    wrt_time: int
    wrt_date: int


# ==============================================================================
# Core FAT12Image Implementation
# ==============================================================================


class FAT12Image:
    """Pure-Python 1.44MB FAT12 floppy image builder, reader, differential syncer, and validator."""

    def __init__(
        self,
        *,
        timestamp: Union[Tuple[int, int, int, int, int, int], datetime] = DEFAULT_TIMESTAMP,
        _raw_buffer: Optional[bytearray] = None,
    ) -> None:
        if isinstance(timestamp, datetime):
            self._timestamp = (
                timestamp.year,
                timestamp.month,
                timestamp.day,
                timestamp.hour,
                timestamp.minute,
                timestamp.second,
            )
        else:
            self._timestamp = tuple(timestamp)  # type: ignore[assignment]

        # Validate default timestamp eagerly
        pack_dos_date(*self._timestamp[:3])
        pack_dos_time(*self._timestamp[3:])

        if _raw_buffer is not None:
            if len(_raw_buffer) != IMAGE_SIZE:
                raise ValueError(
                    f"FAT12 image must be exactly {IMAGE_SIZE} bytes, got {len(_raw_buffer)}"
                )
            self._buf = _raw_buffer
        else:
            self._buf = bytearray(IMAGE_SIZE)
            self._buf[0:BYTES_PER_SECTOR] = build_default_boot_sector()
            # Initialize FAT1 and FAT2 reserved entries 0..1 -> bytes 0xF0, 0xFF, 0xFF
            self._buf[FAT1_OFFSET : FAT1_OFFSET + 3] = bytes([MEDIA_DESCRIPTOR, 0xFF, 0xFF])
            self._buf[FAT2_OFFSET : FAT2_OFFSET + 3] = bytes([MEDIA_DESCRIPTOR, 0xFF, 0xFF])

    # --------------------------------------------------------------------------
    # Construction & Serialization
    # --------------------------------------------------------------------------

    @classmethod
    def from_bytes(
        cls,
        data: Union[bytes, bytearray, memoryview],
        *,
        timestamp: Union[Tuple[int, int, int, int, int, int], datetime] = DEFAULT_TIMESTAMP,
    ) -> "FAT12Image":
        raw = bytearray(data)
        if len(raw) != IMAGE_SIZE:
            raise ValueError(f"FAT12 image must be exactly {IMAGE_SIZE} bytes, got {len(raw)}")
        return cls(timestamp=timestamp, _raw_buffer=raw)

    @classmethod
    def from_file(
        cls,
        path: Union[str, Path],
        *,
        timestamp: Union[Tuple[int, int, int, int, int, int], datetime] = DEFAULT_TIMESTAMP,
    ) -> "FAT12Image":
        img_bytes = Path(path).read_bytes()
        return cls.from_bytes(img_bytes, timestamp=timestamp)

    def to_bytes(self) -> bytes:
        return bytes(self._buf)

    def save(self, path: Union[str, Path]) -> None:
        out_path = Path(path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(self.to_bytes())

    # --------------------------------------------------------------------------
    # Boot Sector & Low-Level FAT / Cluster Operations
    # --------------------------------------------------------------------------

    def write_boot_sector(self, boot_bytes: Union[bytes, bytearray, memoryview]) -> None:
        """Write a 512-byte boot sector to LBA 0 after validating 0x55, 0xAA signature."""
        raw = bytes(boot_bytes)
        if len(raw) != BYTES_PER_SECTOR:
            raise ValueError(
                f"Boot sector must be exactly {BYTES_PER_SECTOR} bytes, got {len(raw)}"
            )
        if raw[510:512] != BOOT_SIGNATURE:
            raise ValueError(
                f"Invalid boot sector signature at 510..511: expected 55aa, got {raw[510:512].hex()}"
            )
        self._buf[0:BYTES_PER_SECTOR] = raw

    def get_fat_entry(self, cluster: int, *, fat_index: int = 0) -> int:
        """Read a 12-bit entry from FAT1 (fat_index=0) or FAT2 (fat_index=1)."""
        if fat_index not in (0, 1):
            raise ValueError(f"fat_index must be 0 or 1, got {fat_index}")
        if not (0 <= cluster < MAX_FAT12_SLOTS):
            raise ValueError(f"FAT12 cluster index out of range: {cluster}")
        base = FAT1_OFFSET if fat_index == 0 else FAT2_OFFSET
        off = base + (cluster * 3) // 2
        word = self._buf[off] | (self._buf[off + 1] << 8)
        if cluster & 1:
            return (word >> 4) & 0xFFF
        return word & 0xFFF

    def set_fat_entry(self, cluster: int, value: int) -> None:
        """Write a 12-bit value identically into both FAT1 (LBA 1..9) and FAT2 (LBA 10..18)."""
        if not (0 <= cluster < MAX_FAT12_SLOTS):
            raise ValueError(f"FAT12 cluster index out of range: {cluster}")
        if not (0 <= value <= 0xFFF):
            raise ValueError(f"FAT12 entry value must fit in 12 bits, got 0x{value:X}")

        rel_off = (cluster * 3) // 2
        for base in (FAT1_OFFSET, FAT2_OFFSET):
            off = base + rel_off
            if cluster & 1:
                self._buf[off] = (self._buf[off] & 0x0F) | ((value & 0x0F) << 4)
                self._buf[off + 1] = (value >> 4) & 0xFF
            else:
                self._buf[off] = value & 0xFF
                self._buf[off + 1] = (self._buf[off + 1] & 0xF0) | ((value >> 8) & 0x0F)

    def _cluster_offset(self, cluster: int) -> int:
        if not (MIN_CLUSTER <= cluster <= MAX_CLUSTER):
            raise ValueError(
                f"Data cluster must be in {MIN_CLUSTER}..{MAX_CLUSTER}, got {cluster}"
            )
        return DATA_OFFSET + (cluster - MIN_CLUSTER) * BYTES_PER_CLUSTER

    def _zero_cluster(self, cluster: int) -> None:
        off = self._cluster_offset(cluster)
        self._buf[off : off + BYTES_PER_CLUSTER] = b"\x00" * BYTES_PER_CLUSTER

    def used_clusters_count(self) -> int:
        return sum(
            1 for c in range(MIN_CLUSTER, MAX_CLUSTER + 1) if self.get_fat_entry(c) != FAT12_FREE
        )

    def free_clusters_count(self) -> int:
        return DATA_CLUSTERS - self.used_clusters_count()

    def get_cluster_chain(self, first_cluster: int) -> List[int]:
        """Follow a FAT12 cluster chain from ``first_cluster`` until EOF (0xFF8..0xFFF)."""
        if first_cluster == 0:
            return []
        if not (MIN_CLUSTER <= first_cluster <= MAX_CLUSTER):
            raise ValueError(f"Invalid starting cluster: {first_cluster}")

        chain: List[int] = []
        seen: Set[int] = set()
        curr = first_cluster
        while True:
            if curr in seen:
                raise ValueError(f"Cyclic FAT12 cluster chain detected at cluster {curr}")
            if not (MIN_CLUSTER <= curr <= MAX_CLUSTER):
                raise ValueError(f"Out-of-range cluster {curr} in chain starting at {first_cluster}")
            nxt = self.get_fat_entry(curr)
            if nxt == FAT12_FREE:
                raise ValueError(
                    f"Broken FAT12 cluster chain: cluster {curr} marked FREE (0x000)"
                )
            if nxt == FAT12_BAD or (MAX_CLUSTER < nxt < FAT12_EOF_MIN):
                raise ValueError(
                    f"Invalid/bad FAT12 entry 0x{nxt:03X} at cluster {curr}"
                )
            seen.add(curr)
            chain.append(curr)
            if nxt >= FAT12_EOF_MIN:
                break
            curr = nxt
        return chain

    def _allocate_clusters(self, count: int) -> List[int]:
        """Deterministically allocate ``count`` free clusters (lowest index first), zeroed & chained."""
        if count <= 0:
            return []
        allocated: List[int] = []
        for c in range(MIN_CLUSTER, MAX_CLUSTER + 1):
            if self.get_fat_entry(c) == FAT12_FREE:
                allocated.append(c)
                if len(allocated) == count:
                    break
        if len(allocated) < count:
            raise OSError(
                f"Not enough free clusters on FAT12 image: requested {count}, available {len(allocated)}"
            )
        for i, c in enumerate(allocated):
            self._zero_cluster(c)
            nxt = allocated[i + 1] if (i + 1 < len(allocated)) else FAT12_EOF
            self.set_fat_entry(c, nxt)
        return allocated

    def _free_cluster_chain(self, first_cluster: int) -> int:
        """Free all clusters in the chain starting at ``first_cluster`` and zero their data."""
        if first_cluster == 0:
            return 0
        chain = self.get_cluster_chain(first_cluster)
        for c in chain:
            self._zero_cluster(c)
            self.set_fat_entry(c, FAT12_FREE)
        return len(chain)

    # --------------------------------------------------------------------------
    # Directory Entry Encoding / Scanning / Slot Allocation
    # --------------------------------------------------------------------------

    def _pack_dir_entry(
        self,
        raw_name: bytes,
        attr: int,
        first_cluster: int,
        size: int,
        timestamp: Optional[Tuple[int, int, int, int, int, int]] = None,
    ) -> bytes:
        if len(raw_name) != 11:
            raise ValueError(f"Directory raw_name must be 11 bytes, got {len(raw_name)}")
        ts = timestamp if timestamp is not None else self._timestamp
        dos_date = pack_dos_date(ts[0], ts[1], ts[2])
        dos_time = pack_dos_time(ts[3], ts[4], ts[5])
        entry = bytearray(DIR_ENTRY_SIZE)
        entry[0:11] = raw_name
        struct.pack_into(
            "<BBBHHHHHHHI",
            entry,
            11,
            attr,
            0x00,  # NT reserved
            0x00,  # Creation time tenths
            dos_time,  # Creation time
            dos_date,  # Creation date
            dos_date,  # Last access date
            0x0000,  # High 16 bits of cluster (0 in FAT12)
            dos_time,  # Write time
            dos_date,  # Write date
            first_cluster,
            size,
        )
        return bytes(entry)

    def _dir_slot_offsets(self, dir_cluster: int) -> List[int]:
        """Return all 32-byte directory entry byte offsets for root (0) or a subdirectory."""
        if dir_cluster == 0:
            return [ROOT_OFFSET + i * DIR_ENTRY_SIZE for i in range(ROOT_ENTRIES)]
        chain = self.get_cluster_chain(dir_cluster)
        offsets: List[int] = []
        for c in chain:
            base = self._cluster_offset(c)
            for i in range(ENTRIES_PER_CLUSTER):
                offsets.append(base + i * DIR_ENTRY_SIZE)
        return offsets

    def _iter_active_dir_slots(
        self, dir_cluster: int, *, include_dots: bool = False
    ) -> List[_DirSlotRef]:
        """Return active normal file/directory entries inside ``dir_cluster`` (0 = root)."""
        results: List[_DirSlotRef] = []
        for off in self._dir_slot_offsets(dir_cluster):
            lead = self._buf[off]
            if lead == ENTRY_END:
                break
            if lead == ENTRY_DELETED:
                continue
            attr = self._buf[off + 11]
            # Skip VFAT Long File Name entries and Volume Label entries
            if attr == ATTR_LFN or (attr & ATTR_VOLUME_ID) != 0:
                continue
            raw_name = bytes(self._buf[off : off + 11])
            if not include_dots and raw_name in (DOT_RAW_NAME, DOTDOT_RAW_NAME):
                continue
            wrt_time, wrt_date, first_cluster, size = struct.unpack_from(
                "<HHHI", self._buf, off + 22
            )
            results.append(
                _DirSlotRef(
                    byte_offset=off,
                    raw_name=raw_name,
                    attr=attr,
                    first_cluster=first_cluster,
                    size=size,
                    wrt_time=wrt_time,
                    wrt_date=wrt_date,
                )
            )
        return results

    def _find_in_dir(self, dir_cluster: int, target_raw_name: bytes) -> Optional[_DirSlotRef]:
        for slot in self._iter_active_dir_slots(dir_cluster, include_dots=False):
            if slot.raw_name == target_raw_name:
                return slot
        return None

    def _allocate_dir_slot(self, dir_cluster: int) -> int:
        """Find a free 32-byte slot in ``dir_cluster``; dynamically chains a new cluster for subdirs."""
        offsets = self._dir_slot_offsets(dir_cluster)
        for off in offsets:
            if self._buf[off] in (ENTRY_END, ENTRY_DELETED):
                return off

        if dir_cluster == 0:
            raise OSError(f"Root directory is full (maximum {ROOT_ENTRIES} entries)")

        # Subdirectory all clusters full (>16 entries): allocate & chain an additional cluster!
        chain = self.get_cluster_chain(dir_cluster)
        new_cluster = self._allocate_clusters(1)[0]
        self.set_fat_entry(chain[-1], new_cluster)
        self.set_fat_entry(new_cluster, FAT12_EOF)
        return self._cluster_offset(new_cluster)

    # --------------------------------------------------------------------------
    # Path Resolution & Hierarchical Directory Operations
    # --------------------------------------------------------------------------

    def _resolve_slot(self, guest_path: str) -> Optional[_DirSlotRef]:
        """Resolve a guest path to its 32-byte ``_DirSlotRef``, or ``None`` if not found."""
        try:
            norm = normalize_guest_path(guest_path)
        except ValueError:
            return None
        if norm == "/":
            return None

        parts = norm.lstrip("/").split("/")
        curr_dir_cluster = 0
        for i, part in enumerate(parts):
            raw11 = validate_and_encode_83_name(part)
            slot = self._find_in_dir(curr_dir_cluster, raw11)
            if slot is None:
                return None
            is_last = i == len(parts) - 1
            if is_last:
                return slot
            if not (slot.attr & ATTR_DIRECTORY):
                return None
            curr_dir_cluster = slot.first_cluster
        return None

    def mkdir(self, guest_dir_path: str) -> int:
        """Create ``guest_dir_path`` and any missing parent directories (attr=0x10, '.' and '..').

        Returns the starting cluster of the target directory (``0`` for root ``'/'``).
        """
        norm = normalize_guest_path(guest_dir_path)
        if norm == "/":
            return 0

        parts = norm.lstrip("/").split("/")
        curr_cluster = 0  # 0 represents Root Directory
        built_path = ""

        for part in parts:
            built_path = f"{built_path}/{part}"
            raw11 = validate_and_encode_83_name(part)
            existing = self._find_in_dir(curr_cluster, raw11)
            if existing is not None:
                if not (existing.attr & ATTR_DIRECTORY):
                    raise FileExistsError(
                        f"Cannot create directory {built_path!r}: regular file already exists"
                    )
                curr_cluster = existing.first_cluster
                continue

            # Allocate cluster for the new subdirectory first, then claim slot in parent
            new_dir_cluster = self._allocate_clusters(1)[0]
            try:
                slot_off = self._allocate_dir_slot(curr_cluster)
            except Exception:
                self._free_cluster_chain(new_dir_cluster)
                raise

            # Write parent directory entry pointing to new_dir_cluster
            self._buf[slot_off : slot_off + DIR_ENTRY_SIZE] = self._pack_dir_entry(
                raw_name=raw11,
                attr=ATTR_DIRECTORY,
                first_cluster=new_dir_cluster,
                size=0,
            )

            # Initialize canonical '.' and '..' entries in new_dir_cluster
            # '..' has first_cluster = 0 when parent is root directory, else parent's cluster
            parent_ref_cluster = 0 if curr_cluster == 0 else curr_cluster
            sub_base = self._cluster_offset(new_dir_cluster)
            self._buf[sub_base : sub_base + DIR_ENTRY_SIZE] = self._pack_dir_entry(
                raw_name=DOT_RAW_NAME,
                attr=ATTR_DIRECTORY,
                first_cluster=new_dir_cluster,
                size=0,
            )
            self._buf[
                sub_base + DIR_ENTRY_SIZE : sub_base + 2 * DIR_ENTRY_SIZE
            ] = self._pack_dir_entry(
                raw_name=DOTDOT_RAW_NAME,
                attr=ATTR_DIRECTORY,
                first_cluster=parent_ref_cluster,
                size=0,
            )

            curr_cluster = new_dir_cluster

        return curr_cluster

    # --------------------------------------------------------------------------
    # Inspection, CRUD & Web IDE Differential Sync API
    # --------------------------------------------------------------------------

    def exists(self, guest_path: str) -> bool:
        """Return True if ``guest_path`` exists in the image (file or directory)."""
        try:
            norm = normalize_guest_path(guest_path)
        except ValueError:
            return False
        if norm == "/":
            return True
        return self._resolve_slot(norm) is not None

    def is_dir(self, guest_path: str) -> bool:
        """Return True if ``guest_path`` exists and is a directory."""
        try:
            norm = normalize_guest_path(guest_path)
        except ValueError:
            return False
        if norm == "/":
            return True
        slot = self._resolve_slot(norm)
        return bool(slot is not None and (slot.attr & ATTR_DIRECTORY))

    def _slot_to_entry_info(self, full_path: str, slot: _DirSlotRef) -> FAT12EntryInfo:
        is_dir = bool(slot.attr & ATTR_DIRECTORY)
        chain_len = len(self.get_cluster_chain(slot.first_cluster)) if slot.first_cluster >= MIN_CLUSTER else 0
        y, m, d = unpack_dos_date(slot.wrt_date)
        hh, mm, ss = unpack_dos_time(slot.wrt_time)
        return FAT12EntryInfo(
            path=full_path,
            name=decode_83_name(slot.raw_name),
            is_dir=is_dir,
            size=0 if is_dir else slot.size,
            first_cluster=slot.first_cluster,
            cluster_count=chain_len,
            attr=slot.attr,
            modified=(y, m, d, hh, mm, ss),
        )

    def stat(self, guest_path: str) -> FAT12EntryInfo:
        """Return ``FAT12EntryInfo`` for ``guest_path``."""
        norm = normalize_guest_path(guest_path)
        if norm == "/":
            return FAT12EntryInfo(
                path="/",
                name="/",
                is_dir=True,
                size=0,
                first_cluster=0,
                cluster_count=0,
                attr=ATTR_DIRECTORY,
                modified=self._timestamp,
            )
        slot = self._resolve_slot(norm)
        if slot is None:
            raise FileNotFoundError(f"Guest path not found: {guest_path!r}")
        return self._slot_to_entry_info(norm, slot)

    def list_tree(self, root: str = "/") -> List[FAT12EntryInfo]:
        """Recursively list all directory and file entries under ``root``."""
        norm_root = normalize_guest_path(root)
        if norm_root == "/":
            start_cluster = 0
            prefix = ""
        else:
            slot = self._resolve_slot(norm_root)
            if slot is None:
                raise FileNotFoundError(f"Directory not found: {root!r}")
            if not (slot.attr & ATTR_DIRECTORY):
                return [self._slot_to_entry_info(norm_root, slot)]
            start_cluster = slot.first_cluster
            prefix = norm_root

        entries: List[FAT12EntryInfo] = []
        visited_dirs: Set[int] = set()

        def _walk(dir_cluster: int, current_prefix: str) -> None:
            if dir_cluster != 0:
                if dir_cluster in visited_dirs:
                    return
                visited_dirs.add(dir_cluster)
            for slot in self._iter_active_dir_slots(dir_cluster, include_dots=False):
                name = decode_83_name(slot.raw_name)
                full_path = f"{current_prefix}/{name}" if current_prefix else f"/{name}"
                info = self._slot_to_entry_info(full_path, slot)
                entries.append(info)
                if info.is_dir and slot.first_cluster >= MIN_CLUSTER:
                    _walk(slot.first_cluster, full_path)

        _walk(start_cluster, prefix)
        return entries

    def read_file(self, guest_path: str) -> bytes:
        """Read and return exact file bytes for ``guest_path``."""
        norm = normalize_guest_path(guest_path)
        if norm == "/":
            raise IsADirectoryError("Cannot read '/' as a regular file")
        slot = self._resolve_slot(norm)
        if slot is None:
            raise FileNotFoundError(f"Guest file not found: {guest_path!r}")
        if slot.attr & ATTR_DIRECTORY:
            raise IsADirectoryError(f"Guest path is a directory: {norm!r}")
        if slot.size == 0:
            return b""
        if slot.first_cluster < MIN_CLUSTER:
            raise ValueError(
                f"Corrupt FAT12 file {norm!r}: size={slot.size} but first_cluster={slot.first_cluster}"
            )
        chain = self.get_cluster_chain(slot.first_cluster)
        capacity = len(chain) * BYTES_PER_CLUSTER
        if capacity < slot.size:
            raise ValueError(
                f"Truncated cluster chain for {norm!r}: size={slot.size} > {capacity} bytes"
            )
        out = bytearray()
        for c in chain:
            off = self._cluster_offset(c)
            out.extend(self._buf[off : off + BYTES_PER_CLUSTER])
        return bytes(out[: slot.size])

    def upsert_file(
        self, guest_path: str, data_bytes: Union[bytes, bytearray, memoryview]
    ) -> None:
        """Create or replace ``guest_path`` (auto-creating parent dirs & reclaiming old clusters)."""
        payload = bytes(data_bytes)
        norm = normalize_guest_path(guest_path)
        if norm == "/":
            raise IsADirectoryError("Cannot write file at root path '/'")

        if "/" in norm[1:]:
            parent_path, filename = norm.rsplit("/", 1)
        else:
            parent_path, filename = "/", norm[1:]

        raw11 = validate_and_encode_83_name(filename)
        parent_cluster = self.mkdir(parent_path)
        existing = self._find_in_dir(parent_cluster, raw11)

        if existing is not None and (existing.attr & ATTR_DIRECTORY):
            raise IsADirectoryError(
                f"Cannot overwrite directory {norm!r} with a regular file"
            )

        needed_clusters = (len(payload) + BYTES_PER_CLUSTER - 1) // BYTES_PER_CLUSTER
        old_chain = (
            self.get_cluster_chain(existing.first_cluster)
            if (existing is not None and existing.first_cluster >= MIN_CLUSTER)
            else []
        )

        # Check whether creating a new entry will also need 1 directory-extension cluster
        extra_dir_cluster = 0
        if existing is None:
            dir_offsets = self._dir_slot_offsets(parent_cluster)
            has_free_slot = any(
                self._buf[off] in (ENTRY_END, ENTRY_DELETED) for off in dir_offsets
            )
            if not has_free_slot:
                if parent_cluster == 0:
                    raise OSError(f"Root directory is full (maximum {ROOT_ENTRIES} entries)")
                extra_dir_cluster = 1

        available = self.free_clusters_count() + len(old_chain)
        if needed_clusters + extra_dir_cluster > available:
            raise OSError(
                f"Insufficient space on FAT12 floppy for {norm!r}: "
                f"need {needed_clusters + extra_dir_cluster} clusters, available {available}"
            )

        # Free old cluster chain first so reclaimed clusters are immediately reusable
        if existing is not None and existing.first_cluster >= MIN_CLUSTER:
            self._free_cluster_chain(existing.first_cluster)

        # Allocate and populate new file clusters (0 clusters when payload is empty)
        if len(payload) == 0:
            first_cluster = 0
        else:
            new_chain = self._allocate_clusters(needed_clusters)
            first_cluster = new_chain[0]
            for idx, c in enumerate(new_chain):
                chunk = payload[idx * BYTES_PER_CLUSTER : (idx + 1) * BYTES_PER_CLUSTER]
                off = self._cluster_offset(c)
                self._buf[off : off + len(chunk)] = chunk
                if len(chunk) < BYTES_PER_CLUSTER:
                    self._buf[off + len(chunk) : off + BYTES_PER_CLUSTER] = b"\x00" * (
                        BYTES_PER_CLUSTER - len(chunk)
                    )

        slot_off = (
            existing.byte_offset
            if existing is not None
            else self._allocate_dir_slot(parent_cluster)
        )
        self._buf[slot_off : slot_off + DIR_ENTRY_SIZE] = self._pack_dir_entry(
            raw_name=raw11,
            attr=ATTR_ARCHIVE,
            first_cluster=first_cluster,
            size=len(payload),
        )

    def delete_file(self, guest_path: str) -> None:
        """Delete a regular file at ``guest_path`` and free its FAT cluster chain."""
        norm = normalize_guest_path(guest_path)
        if norm == "/":
            raise IsADirectoryError("Cannot delete root directory '/'")
        slot = self._resolve_slot(norm)
        if slot is None:
            raise FileNotFoundError(f"Guest file not found: {guest_path!r}")
        if slot.attr & ATTR_DIRECTORY:
            raise IsADirectoryError(f"Cannot delete directory with delete_file(): {norm!r}")

        if slot.first_cluster >= MIN_CLUSTER:
            self._free_cluster_chain(slot.first_cluster)

        # Mark directory slot deleted (0xE5) and scrub remaining 31 bytes
        self._buf[slot.byte_offset] = ENTRY_DELETED
        self._buf[slot.byte_offset + 1 : slot.byte_offset + DIR_ENTRY_SIZE] = b"\x00" * (
            DIR_ENTRY_SIZE - 1
        )

    def add_host_dir(self, guest_dir_path: str, host_dir_path: Union[str, Path]) -> int:
        """Deterministically mirror all files/subdirs from ``host_dir_path`` into ``guest_dir_path``."""
        host_dir = Path(host_dir_path)
        if not host_dir.is_dir():
            raise FileNotFoundError(f"Host directory does not exist: {host_dir}")
        norm_dir = normalize_guest_path(guest_dir_path)
        self.mkdir(norm_dir)
        added = 0
        for child in sorted(host_dir.iterdir(), key=lambda p: p.name.upper()):
            if child.name.startswith("."):
                continue
            target_guest = (
                f"/{child.name.upper()}"
                if norm_dir == "/"
                else f"{norm_dir}/{child.name.upper()}"
            )
            if child.is_dir():
                added += self.add_host_dir(target_guest, child)
            elif child.is_file():
                self.upsert_file(target_guest, child.read_bytes())
                added += 1
        return added

    def extract_user_files(
        self, include_prefixes: Sequence[str] = ("/HOME", "/SRC", "/ETC")
    ) -> Dict[str, bytes]:
        """Extract all regular files residing under ``include_prefixes`` as a {guest_path: bytes} map."""
        norm_prefixes = [normalize_guest_path(p) for p in include_prefixes]
        extracted: Dict[str, bytes] = {}
        for entry in self.list_tree("/"):
            if entry.is_dir:
                continue
            for pref in norm_prefixes:
                if pref == "/" or entry.path == pref or entry.path.startswith(pref + "/"):
                    extracted[entry.path] = self.read_file(entry.path)
                    break
        return extracted

    def apply_overlay(self, files_map: Mapping[str, bytes]) -> None:
        """Apply a {guest_path: bytes} differential overlay deterministically onto this image."""
        for guest_path in sorted(files_map.keys()):
            self.upsert_file(guest_path, files_map[guest_path])

    # --------------------------------------------------------------------------
    # Comprehensive FAT12 Filesystem Integrity Checker (fsck)
    # --------------------------------------------------------------------------

    def fsck(self, *, allow_lfn: bool = False) -> FsckResult:
        """Validate image geometry, FAT mirror, cluster chains, '.'/'..', cross-links, and orphans."""
        errors: List[str] = []
        warnings: List[str] = []
        lfn_count = 0

        if len(self._buf) != IMAGE_SIZE:
            return FsckResult(
                ok=False,
                errors=[f"Invalid image size: expected {IMAGE_SIZE} bytes, got {len(self._buf)}"],
            )

        # 1. Boot signature & BPB check
        if self._buf[510:512] != BOOT_SIGNATURE:
            errors.append(
                f"Invalid boot signature at 510..511: expected 55aa, got {self._buf[510:512].hex()}"
            )

        (
            bps,
            spc,
            res_sec,
            nfats,
            root_ent,
            tot_sec,
            media,
            spf,
            spt,
            nheads,
        ) = struct.unpack_from("<HBHBHHBHHH", self._buf, 11)
        expected_bpb = (
            ("bytes_per_sector", bps, BYTES_PER_SECTOR),
            ("sectors_per_cluster", spc, SECTORS_PER_CLUSTER),
            ("reserved_sectors", res_sec, RESERVED_SECTORS),
            ("num_fats", nfats, NUM_FATS),
            ("root_entries", root_ent, ROOT_ENTRIES),
            ("total_sectors", tot_sec, TOTAL_SECTORS),
            ("media_descriptor", media, MEDIA_DESCRIPTOR),
            ("sectors_per_fat", spf, SECTORS_PER_FAT),
            ("sectors_per_track", spt, SECTORS_PER_TRACK),
            ("num_heads", nheads, NUM_HEADS),
        )
        for field_name, actual, expected in expected_bpb:
            if actual != expected:
                errors.append(f"BPB {field_name} mismatch: expected {expected}, got {actual}")

        # 2. FAT1 == FAT2 mirror & media descriptor check
        fat1 = self._buf[FAT1_OFFSET : FAT1_OFFSET + FAT_BYTES]
        fat2 = self._buf[FAT2_OFFSET : FAT2_OFFSET + FAT_BYTES]
        if fat1 != fat2:
            diff_idx = next(i for i in range(FAT_BYTES) if fat1[i] != fat2[i])
            errors.append(
                f"FAT1 != FAT2 mismatch at byte offset {diff_idx} "
                f"(FAT1=0x{fat1[diff_idx]:02X}, FAT2=0x{fat2[diff_idx]:02X})"
            )

        if bytes(fat1[0:3]) != bytes([MEDIA_DESCRIPTOR, 0xFF, 0xFF]):
            errors.append(
                f"Invalid FAT header bytes 0..2: expected f0ffff, got {bytes(fat1[0:3]).hex()}"
            )

        # Validate FAT entries in 2..MAX_FAT12_SLOTS-1
        used_clusters = 0
        for c in range(MIN_CLUSTER, MAX_CLUSTER + 1):
            val = self.get_fat_entry(c, fat_index=0)
            if val != FAT12_FREE:
                used_clusters += 1
            if val == 0x001 or val == FAT12_BAD or (MAX_CLUSTER < val < FAT12_EOF_MIN):
                errors.append(f"Invalid FAT12 entry value 0x{val:03X} at cluster {c}")

        for c in range(MAX_CLUSTER + 1, MAX_FAT12_SLOTS):
            val = self.get_fat_entry(c, fat_index=0)
            if val != FAT12_FREE:
                errors.append(
                    f"Out-of-bounds FAT12 slot {c} (> {MAX_CLUSTER}) is non-zero: 0x{val:03X}"
                )

        # 3. Traverse directory tree, track cluster ownership, detect cross-links & cycles
        cluster_owner: Dict[int, str] = {}

        def _claim_chain(start_cluster: int, owner: str) -> Tuple[List[int], bool]:
            chain: List[int] = []
            seen_local: Set[int] = set()
            curr = start_cluster
            while True:
                if not (MIN_CLUSTER <= curr <= MAX_CLUSTER):
                    errors.append(f"{owner}: out-of-range cluster number {curr}")
                    return chain, False
                if curr in seen_local:
                    errors.append(f"{owner}: cluster chain cycle detected at cluster {curr}")
                    return chain, False
                if curr in cluster_owner:
                    errors.append(
                        f"Cross-linked cluster {curr}: claimed by both "
                        f"{cluster_owner[curr]!r} and {owner!r}"
                    )
                    return chain, False
                nxt = self.get_fat_entry(curr, fat_index=0)
                if nxt == FAT12_FREE:
                    errors.append(f"{owner}: cluster {curr} is marked FREE (0x000) in FAT")
                    return chain, False
                seen_local.add(curr)
                cluster_owner[curr] = owner
                chain.append(curr)
                if nxt >= FAT12_EOF_MIN:
                    return chain, True
                if nxt < MIN_CLUSTER or nxt > MAX_CLUSTER:
                    errors.append(
                        f"{owner}: cluster {curr} has invalid next FAT value 0x{nxt:03X}"
                    )
                    return chain, False
                curr = nxt

        def _check_directory(
            dir_path: str,
            slot_offsets: List[int],
            is_subdir: bool,
            self_cluster: int,
            parent_cluster: int,
        ) -> None:
            nonlocal lfn_count
            seen_short_names: Set[bytes] = set()
            start_idx = 0

            if is_subdir:
                if len(slot_offsets) < 2:
                    errors.append(f"{dir_path}: subdirectory has fewer than 2 entry slots")
                    return
                # Slot 0 must be canonical '.'
                off0 = slot_offsets[0]
                raw0 = bytes(self._buf[off0 : off0 + 11])
                attr0 = self._buf[off0 + 11]
                clus0, size0 = struct.unpack_from("<HI", self._buf, off0 + 26)
                if (
                    raw0 != DOT_RAW_NAME
                    or not (attr0 & ATTR_DIRECTORY)
                    or clus0 != self_cluster
                    or size0 != 0
                ):
                    errors.append(
                        f"{dir_path}: invalid '.' entry "
                        f"(name={raw0!r}, attr=0x{attr0:02X}, cluster={clus0} expected {self_cluster}, size={size0})"
                    )

                # Slot 1 must be canonical '..'
                off1 = slot_offsets[1]
                raw1 = bytes(self._buf[off1 : off1 + 11])
                attr1 = self._buf[off1 + 11]
                clus1, size1 = struct.unpack_from("<HI", self._buf, off1 + 26)
                if (
                    raw1 != DOTDOT_RAW_NAME
                    or not (attr1 & ATTR_DIRECTORY)
                    or clus1 != parent_cluster
                    or size1 != 0
                ):
                    errors.append(
                        f"{dir_path}: invalid '..' entry "
                        f"(name={raw1!r}, attr=0x{attr1:02X}, cluster={clus1} expected {parent_cluster}, size={size1})"
                    )
                start_idx = 2

            for idx in range(start_idx, len(slot_offsets)):
                off = slot_offsets[idx]
                lead = self._buf[off]
                if lead == ENTRY_END:
                    break
                if lead == ENTRY_DELETED:
                    continue

                attr = self._buf[off + 11]
                if attr == ATTR_LFN:
                    lfn_count += 1
                    if not allow_lfn:
                        errors.append(
                            f"{dir_path}[slot {idx}]: VFAT LFN entry (attr=0x0F) disallowed without --allow-lfn"
                        )
                    continue

                raw_name = bytes(self._buf[off : off + 11])
                clus_hi = struct.unpack_from("<H", self._buf, off + 20)[0]
                first_clus, fsize = struct.unpack_from("<HI", self._buf, off + 26)

                if (attr & ATTR_VOLUME_ID) != 0:
                    if first_clus != 0:
                        errors.append(
                            f"{dir_path}[slot {idx}]: volume label has non-zero cluster {first_clus}"
                        )
                    continue

                if raw_name in (DOT_RAW_NAME, DOTDOT_RAW_NAME):
                    errors.append(
                        f"{dir_path}[slot {idx}]: unexpected '.'/'..' entry outside subdir slots 0..1"
                    )
                    continue

                if clus_hi != 0:
                    errors.append(
                        f"{dir_path}[slot {idx}]: non-zero high cluster word 0x{clus_hi:04X} in FAT12"
                    )

                if raw_name in seen_short_names:
                    errors.append(
                        f"{dir_path}: duplicate 8.3 entry {decode_83_name(raw_name)!r}"
                    )
                seen_short_names.add(raw_name)

                name_str = decode_83_name(raw_name)
                child_path = f"/{name_str}" if dir_path == "/" else f"{dir_path}/{name_str}"

                if attr & ATTR_DIRECTORY:
                    if fsize != 0:
                        errors.append(
                            f"{child_path}: directory entry has non-zero size {fsize}"
                        )
                    if first_clus < MIN_CLUSTER or first_clus > MAX_CLUSTER:
                        errors.append(
                            f"{child_path}: directory has invalid first_cluster={first_clus}"
                        )
                        continue
                    sub_chain, ok_chain = _claim_chain(first_clus, child_path)
                    if sub_chain:
                        sub_offsets: List[int] = []
                        for c in sub_chain:
                            cbase = self._cluster_offset(c)
                            for s_i in range(ENTRIES_PER_CLUSTER):
                                sub_offsets.append(cbase + s_i * DIR_ENTRY_SIZE)
                        if ok_chain:
                            _check_directory(
                                dir_path=child_path,
                                slot_offsets=sub_offsets,
                                is_subdir=True,
                                self_cluster=first_clus,
                                parent_cluster=0 if dir_path == "/" else self_cluster,
                            )
                else:
                    if fsize == 0:
                        if first_clus != 0:
                            errors.append(
                                f"{child_path}: 0-byte file must have first_cluster=0, got {first_clus}"
                            )
                    else:
                        if first_clus < MIN_CLUSTER or first_clus > MAX_CLUSTER:
                            errors.append(
                                f"{child_path}: {fsize}-byte file has invalid first_cluster={first_clus}"
                            )
                            continue
                        file_chain, ok_chain = _claim_chain(first_clus, child_path)
                        if ok_chain:
                            expected_clusters = (
                                fsize + BYTES_PER_CLUSTER - 1
                            ) // BYTES_PER_CLUSTER
                            if len(file_chain) != expected_clusters:
                                errors.append(
                                    f"{child_path}: size {fsize} B requires {expected_clusters} clusters, "
                                    f"but FAT chain has {len(file_chain)}"
                                )

        root_offsets = [ROOT_OFFSET + i * DIR_ENTRY_SIZE for i in range(ROOT_ENTRIES)]
        _check_directory(
            dir_path="/",
            slot_offsets=root_offsets,
            is_subdir=False,
            self_cluster=0,
            parent_cluster=0,
        )

        # 4. Orphan allocated clusters check
        for c in range(MIN_CLUSTER, MAX_CLUSTER + 1):
            val = self.get_fat_entry(c, fat_index=0)
            if val != FAT12_FREE and c not in cluster_owner:
                errors.append(
                    f"Orphan allocated cluster {c} (FAT=0x{val:03X}) is not referenced by any entry"
                )

        return FsckResult(
            ok=len(errors) == 0,
            errors=errors,
            warnings=warnings,
            used_clusters=used_clusters,
            total_clusters=DATA_CLUSTERS,
            lfn_entries=lfn_count,
        )


# ==============================================================================
# Module-Level fsck Convenience Helpers
# ==============================================================================


def fsck_bytes(data: Union[bytes, bytearray, memoryview], *, allow_lfn: bool = False) -> FsckResult:
    """Run full FAT12 ``fsck`` on raw image bytes, returning ``FsckResult`` even on bad size."""
    raw = bytearray(data)
    if len(raw) != IMAGE_SIZE:
        return FsckResult(
            ok=False,
            errors=[f"Invalid image size: expected {IMAGE_SIZE} bytes, got {len(raw)}"],
        )
    return FAT12Image.from_bytes(raw).fsck(allow_lfn=allow_lfn)


def fsck_file(path: Union[str, Path], *, allow_lfn: bool = False) -> FsckResult:
    """Run full FAT12 ``fsck`` on an image file on disk."""
    p = Path(path)
    if not p.is_file():
        return FsckResult(ok=False, errors=[f"Image file does not exist: {p}"])
    return fsck_bytes(p.read_bytes(), allow_lfn=allow_lfn)


# ==============================================================================
# CLI Implementation
# ==============================================================================


def _flatten_opt(groups: Optional[List[List[str]]]) -> List[str]:
    if not groups:
        return []
    return [item for group in groups for item in group]


def _parse_mapping_spec(spec: str, flag_name: str) -> Tuple[str, Path]:
    if "=" not in spec:
        raise ValueError(f"Expected <guest_path>=<host_path> for {flag_name}, got {spec!r}")
    guest_part, host_part = spec.split("=", 1)
    if not guest_part or not host_part:
        raise ValueError(f"Invalid empty side in {flag_name} spec: {spec!r}")
    return guest_part, Path(host_part)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Deterministic pure-Python 1.44MB FAT12 image builder and injector."
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--create", metavar="OUT_IMG", help="Create a new 1,474,560-byte FAT12 image.")
    mode.add_argument(
        "--inject",
        nargs="+",
        metavar="ARG",
        help="Inject/update file(s): --inject <img_path> <guest_path>=<host_path> [...]",
    )
    mode.add_argument("--list", dest="list_img", metavar="IMG_PATH", help="List image contents.")

    parser.add_argument(
        "--boot",
        metavar="BOOT_BIN",
        help="512-byte boot sector binary to write at LBA 0 (with --create).",
    )
    parser.add_argument(
        "--mkdir",
        action="append",
        nargs="+",
        metavar="GUEST_DIR",
        help="Create subdirectory(ies) inside image (e.g. --mkdir /BIN /SYS).",
    )
    parser.add_argument(
        "--add",
        action="append",
        nargs="+",
        metavar="GUEST=HOST",
        help="Add file(s) to image (e.g. --add /KERNEL.BIN=build/bin/kernel.bin).",
    )
    parser.add_argument(
        "--add-dir",
        action="append",
        nargs="+",
        metavar="GUEST_DIR=HOST_DIR",
        help="Recursively add host directory contents (e.g. --add-dir /BIN=build/bin).",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    try:
        if args.create:
            img = FAT12Image()
            if args.boot:
                boot_bytes = Path(args.boot).read_bytes()
                img.write_boot_sector(boot_bytes)

            for d in _flatten_opt(args.mkdir):
                img.mkdir(d)

            for spec in _flatten_opt(args.add):
                guest_path, host_path = _parse_mapping_spec(spec, "--add")
                img.upsert_file(guest_path, host_path.read_bytes())

            for spec in _flatten_opt(args.add_dir):
                guest_dir, host_dir = _parse_mapping_spec(spec, "--add-dir")
                img.add_host_dir(guest_dir, host_dir)

            report = img.fsck(allow_lfn=False)
            if not report.ok:
                for err in report.errors:
                    print(f"[mkfat12_image] FSCK ERROR: {err}", file=sys.stderr)
                return 1

            img.save(args.create)
            used = img.used_clusters_count()
            print(
                f"[mkfat12_image] Created {args.create} ({IMAGE_SIZE:,} B, "
                f"clusters {used} / {DATA_CLUSTERS})"
            )
            return 0

        if args.inject:
            if len(args.inject) < 2:
                parser.error("--inject requires <img_path> <guest_path>=<host_path> [...]")
            img_path = Path(args.inject[0])
            img = FAT12Image.from_file(img_path)
            for spec in args.inject[1:]:
                guest_path, host_path = _parse_mapping_spec(spec, "--inject")
                img.upsert_file(guest_path, host_path.read_bytes())
            img.save(img_path)
            print(
                f"[mkfat12_image] Injected {len(args.inject) - 1} file(s) into {img_path} "
                f"(clusters {img.used_clusters_count()} / {DATA_CLUSTERS})"
            )
            return 0

        if args.list_img:
            img = FAT12Image.from_file(args.list_img)
            entries = img.list_tree("/")
            print(f"FAT12 Image: {args.list_img} ({IMAGE_SIZE:,} bytes)")
            print(f"Clusters   : {img.used_clusters_count()} / {DATA_CLUSTERS} used")
            print(f"{'TYPE':<6} {'SIZE':>8} {'CLUSTERS':>8} {'FIRST':>6}  PATH")
            print("-" * 60)
            for e in entries:
                kind = "DIR" if e.is_dir else "FILE"
                print(
                    f"{kind:<6} {e.size:>8} {e.cluster_count:>8} {e.first_cluster:>6}  {e.path}"
                )
            return 0

    except Exception as exc:
        print(f"[mkfat12_image] ERROR: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
