#!/usr/bin/env python3
"""FAT12 floppy image integrity (fsck) and cluster/size budget gate.

Validates a 1.44MB (1,474,560-byte) FAT12 floppy image, prints cluster consumption
(``used / 2847``), per-directory breakdown, and top 10 largest files, and enforces
configurable cluster and binary size budgets.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple, Union

try:
    from tools.mkfat12_image import (
        BYTES_PER_CLUSTER,
        DATA_CLUSTERS,
        FAT12EntryInfo,
        FAT12Image,
        FsckResult,
        IMAGE_SIZE,
        fsck_file,
    )
except ImportError:
    from mkfat12_image import (  # type: ignore[no-redef]
        BYTES_PER_CLUSTER,
        DATA_CLUSTERS,
        FAT12EntryInfo,
        FAT12Image,
        FsckResult,
        IMAGE_SIZE,
        fsck_file,
    )


@dataclass(frozen=True)
class DirBreakdownRow:
    """Cluster and byte accounting for a single directory in a FAT12 image."""

    dir_path: str
    file_count: int
    file_bytes: int
    dir_clusters: int
    file_clusters: int

    @property
    def total_clusters(self) -> int:
        return self.dir_clusters + self.file_clusters


@dataclass
class BudgetReport:
    """Structured result of running ``check_floppy_budget()`` on an image."""

    image_path: str
    ok: bool
    fsck: FsckResult
    used_clusters: int
    total_clusters: int
    used_percent: float
    max_used_percent: float
    directory_breakdown: List[DirBreakdownRow] = field(default_factory=list)
    top_files: List[FAT12EntryInfo] = field(default_factory=list)
    budget_violations: List[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        return self.ok


def _parent_dir(guest_path: str) -> str:
    if "/" not in guest_path[1:]:
        return "/"
    return guest_path.rsplit("/", 1)[0]


def _is_app_binary(entry: FAT12EntryInfo) -> bool:
    if entry.is_dir or entry.name == "KERNEL.BIN":
        return False
    return entry.path.startswith("/BIN/") or entry.name.endswith(".BIN")


def check_floppy_budget(
    image_path: Union[str, Path],
    *,
    allow_lfn: bool = False,
    max_used_percent: float = 40.0,
    max_app_bytes: Optional[int] = None,
    max_kernel_bytes: Optional[int] = None,
) -> BudgetReport:
    """Run full FAT12 ``fsck`` and enforce cluster/binary size budgets on ``image_path``."""
    path = Path(image_path)
    fsck_res = fsck_file(path, allow_lfn=allow_lfn)

    used_clusters = fsck_res.used_clusters
    total_clusters = DATA_CLUSTERS
    used_percent = (used_clusters / total_clusters) * 100.0 if total_clusters else 0.0

    violations: List[str] = []
    if not fsck_res.ok:
        for err in fsck_res.errors:
            violations.append(f"FSCK: {err}")

    if used_percent > max_used_percent:
        violations.append(
            f"Cluster usage {used_percent:.2f}% ({used_clusters} / {total_clusters}) "
            f"exceeds --max-used-percent {max_used_percent:.2f}%"
        )

    dir_rows: List[DirBreakdownRow] = []
    top_files: List[FAT12EntryInfo] = []

    if path.is_file() and path.stat().st_size == IMAGE_SIZE:
        try:
            img = FAT12Image.from_file(path)
            entries = img.list_tree("/")

            # Seed breakdown map with root '/' and all subdirectories
            dir_meta: Dict[str, Tuple[int, List[FAT12EntryInfo]]] = {"/": (0, [])}
            files_only: List[FAT12EntryInfo] = []

            for e in entries:
                if e.is_dir:
                    dir_meta.setdefault(e.path, (e.cluster_count, []))
                else:
                    files_only.append(e)
                    pdir = _parent_dir(e.path)
                    if pdir not in dir_meta:
                        dir_meta[pdir] = (0, [])
                    dir_meta[pdir][1].append(e)

            for dpath in sorted(dir_meta.keys()):
                d_clusters, d_files = dir_meta[dpath]
                dir_rows.append(
                    DirBreakdownRow(
                        dir_path=dpath,
                        file_count=len(d_files),
                        file_bytes=sum(f.size for f in d_files),
                        dir_clusters=d_clusters,
                        file_clusters=sum(f.cluster_count for f in d_files),
                    )
                )

            top_files = sorted(files_only, key=lambda f: (-f.size, f.path))[:10]

            if max_kernel_bytes is not None:
                for f in files_only:
                    if f.name == "KERNEL.BIN" and f.size > max_kernel_bytes:
                        violations.append(
                            f"Kernel binary {f.path} ({f.size:,} B) exceeds "
                            f"--max-kernel-bytes ({max_kernel_bytes:,} B)"
                        )

            if max_app_bytes is not None:
                for f in files_only:
                    if _is_app_binary(f) and f.size > max_app_bytes:
                        violations.append(
                            f"App binary {f.path} ({f.size:,} B) exceeds "
                            f"--max-app-bytes ({max_app_bytes:,} B)"
                        )
        except Exception as exc:
            if fsck_res.ok:
                violations.append(f"Tree inspection failed: {exc}")

    return BudgetReport(
        image_path=str(path),
        ok=(len(violations) == 0),
        fsck=fsck_res,
        used_clusters=used_clusters,
        total_clusters=total_clusters,
        used_percent=used_percent,
        max_used_percent=max_used_percent,
        directory_breakdown=dir_rows,
        top_files=top_files,
        budget_violations=violations,
    )


def format_budget_report(report: BudgetReport) -> str:
    """Format a human-readable summary of ``BudgetReport``."""
    lines: List[str] = []
    used_bytes = report.used_clusters * BYTES_PER_CLUSTER
    free_clusters = report.total_clusters - report.used_clusters
    free_bytes = free_clusters * BYTES_PER_CLUSTER

    lines.append(f"=== FAT12 Floppy Budget Report: {report.image_path} ===")
    lines.append(
        f"FSCK status   : {'PASS' if report.fsck.ok else f'FAIL ({len(report.fsck.errors)} error(s))'}"
    )
    if report.fsck.lfn_entries:
        lines.append(f"VFAT LFN slots: {report.fsck.lfn_entries}")
    lines.append(
        f"Cluster usage : {report.used_clusters} / {report.total_clusters} "
        f"({report.used_percent:.2f}% used, budget <= {report.max_used_percent:.2f}%)"
    )
    lines.append(
        f"Data capacity : {used_bytes:,} B used | {free_bytes:,} B free ({free_clusters} clusters)"
    )

    lines.append("")
    lines.append("Directory breakdown:")
    lines.append(
        f"  {'DIRECTORY':<20} {'FILES':>6} {'FILE_BYTES':>12} {'DIR_CLUS':>9} {'TOT_CLUS':>9}"
    )
    lines.append("  " + "-" * 60)
    if report.directory_breakdown:
        for row in report.directory_breakdown:
            lines.append(
                f"  {row.dir_path:<20} {row.file_count:>6} {row.file_bytes:>12,} "
                f"{row.dir_clusters:>9} {row.total_clusters:>9}"
            )
    else:
        lines.append("  (unavailable)")

    lines.append("")
    lines.append("Top 10 largest files:")
    if report.top_files:
        for idx, f in enumerate(report.top_files, start=1):
            lines.append(
                f"  {idx:>2}. {f.path:<28} {f.size:>9,} B  ({f.cluster_count:>4} clusters)"
            )
    else:
        lines.append("  (no regular files)")

    lines.append("")
    if report.ok:
        lines.append("BUDGET GATE: PASS")
    else:
        lines.append(f"BUDGET GATE: FAIL ({len(report.budget_violations)} violation(s))")
        for v in report.budget_violations:
            lines.append(f"  - {v}")

    return "\n".join(lines)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run FAT12 fsck and enforce floppy cluster/binary size budgets."
    )
    parser.add_argument(
        "image",
        nargs="?",
        default=None,
        help="Path to 1.44MB FAT12 .img file (default: os-image.img).",
    )
    parser.add_argument(
        "--image",
        dest="image_opt",
        default=None,
        help="Optional flag alias for the FAT12 .img file path.",
    )
    parser.add_argument(
        "--allow-lfn",
        action="store_true",
        help="Allow legacy VFAT Long File Name entries (attr == 0x0F) during fsck.",
    )
    parser.add_argument(
        "--max-used-percent",
        type=float,
        default=40.0,
        help="Maximum allowed cluster usage percentage out of 2847 clusters (default: 40.0).",
    )
    parser.add_argument(
        "--max-app-bytes",
        type=int,
        default=None,
        help="Maximum allowed size in bytes for any single application .BIN binary.",
    )
    parser.add_argument(
        "--max-kernel-bytes",
        type=int,
        default=None,
        help="Maximum allowed size in bytes for KERNEL.BIN.",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    target_image = args.image_opt or args.image or "os-image.img"

    report = check_floppy_budget(
        target_image,
        allow_lfn=args.allow_lfn,
        max_used_percent=args.max_used_percent,
        max_app_bytes=args.max_app_bytes,
        max_kernel_bytes=args.max_kernel_bytes,
    )
    print(format_budget_report(report))
    return 0 if report.ok else 1


if __name__ == "__main__":
    sys.exit(main())
