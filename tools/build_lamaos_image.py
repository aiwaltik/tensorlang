#!/usr/bin/env python3
"""Parallel Pure-Python + NASM Builder for LamaOS v5.0 Hierarchical FAT12 Image.

Compiles bootloader, KERNEL.BIN, resident servers (SYSUI.BIN, SYSNET.BIN), and all
userland programs in parallel, packs os-image.img with /SYS, /BIN, /ETC, /DOC, /SRC,
/HOME directories, runs FAT12 fsck(), and enforces floppy disk budget.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import contextlib
import io
import math
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tensorlang.core.progress import ProgressSpinner  # noqa: E402
from tools.mkfat12_image import DATA_CLUSTERS, FAT12Image  # noqa: E402
from tools.pack_tlx1 import pack_tlx1_bytes  # noqa: E402


def _ensure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


class _ParallelBuildSpinner:
    """Animated console spinner for parallel builds in the main process."""

    def __init__(self, total: int, enabled: bool = True):
        self.total = total
        self.enabled = enabled and sys.stdout.isatty()
        self.done = 0
        self.active: Set[str] = set()
        self._lock = threading.Lock()
        self._running = False
        self._frame_idx = 0
        self._thread: Optional[threading.Thread] = None

    def start(self, initial_active: List[str]) -> None:
        with self._lock:
            self.active = set(initial_active)
        if not self.enabled:
            return
        self._running = True
        self._thread = threading.Thread(target=self._spin, daemon=True)
        self._thread.start()

    def _format_status(self) -> str:
        frame = ProgressSpinner.FRAMES[self._frame_idx % len(ProgressSpinner.FRAMES)]
        with self._lock:
            done = self.done
            names = sorted(self.active)
        if not names:
            active_str = "Завершение..."
        elif len(names) <= 3:
            active_str = ", ".join(names)
        else:
            active_str = f"{', '.join(names[:3])} +{len(names) - 3}"
        return (
            f"\r\033[K\033[36m[{frame}]\033[0m "
            f"\033[1m[{done}/{self.total}]\033[0m "
            f"\033[90mКомпиляция: {active_str}\033[0m"
        )

    def _spin(self) -> None:
        while self._running:
            text = self._format_status()
            self._frame_idx += 1
            try:
                sys.stdout.write(text)
                sys.stdout.flush()
            except Exception:
                pass
            time.sleep(0.08)

    def mark_done(
        self,
        label: str,
        src_name: str,
        size_bytes: int,
        dt: float,
        err: Optional[str],
        cached: bool = False,
        extra_output: str = "",
    ) -> None:
        sectors = math.ceil(size_bytes / 512) if size_bytes > 0 else 0
        size_str = f"{size_bytes} байт" if size_bytes < 1024 else f"{size_bytes / 1024:.1f} КБ"
        with self._lock:
            self.done += 1
            self.active.discard(src_name)
            done = self.done

        if cached:
            return

        if self.enabled:
            clear = "\r\033[K"
            if err:
                line = f"{clear}\033[91m[✗]\033[0m [{done}/{self.total}] \033[1m{src_name:<22}\033[0m: \033[91m{err}\033[0m\n"
                sys.stderr.write(line)
                if extra_output.strip():
                    sys.stderr.write(extra_output.rstrip() + "\n")
                sys.stderr.flush()
            else:
                line = (
                    f"{clear}\033[92m[✓]\033[0m [{done}/{self.total}] "
                    f"\033[1m{src_name:<22}\033[0m ➔ "
                    f"\033[96m{label:<20}\033[0m "
                    f"\033[90m({size_str}, {sectors} сект., {dt:.2f}s)\033[0m\n"
                )
                sys.stdout.write(line)
                sys.stdout.flush()
        else:
            if err:
                print(f"  [{done}/{self.total}] [FAIL] {label}: {err}", file=sys.stderr, flush=True)
                if extra_output.strip():
                    print(extra_output.rstrip(), file=sys.stderr, flush=True)
            else:
                print(f"  [{done}/{self.total}] [OK]   {label} ({size_bytes} B in {dt:.2f}s)", flush=True)

    def stop(self) -> None:
        self._running = False
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=0.3)
        if self.enabled:
            try:
                sys.stdout.write("\r\033[K")
                sys.stdout.flush()
            except Exception:
                pass

EXCLUDED_DIRS = {"lib", "pdirect", "test", "__pycache__"}
EXCLUDED_SUFFIXES = (
    "_ui.tns",
    "_lib.tns",
    "_cmds.tns",
    "_tables.tns",
    "_codegen.tns",
    "_lexer.tns",
    "_buffer.tns",
    "_parser.tns",
    "_ast.tns",
    "_test.tns",
)


def discover_program_sources(prog_root: Path) -> List[Tuple[str, Path]]:
    """Return sorted list of (GUEST_BIN_NAME, source_path) for all LamaOS apps."""
    found: Dict[str, Path] = {}
    for sub in sorted(prog_root.iterdir(), key=lambda p: p.name.lower()):
        if not sub.is_dir() or sub.name.lower() in EXCLUDED_DIRS or sub.name.startswith("."):
            continue
        candidate = sub / f"{sub.name}.tns"
        if candidate.is_file():
            found[f"{sub.name.upper()}.BIN"] = candidate
    for top_tns in sorted(prog_root.glob("*.tns"), key=lambda p: p.name.lower()):
        lname = top_tns.name.lower()
        if lname == "library.tns" or lname.startswith("test_") or lname.endswith(EXCLUDED_SUFFIXES):
            continue
        bname = f"{top_tns.stem.upper()}.BIN"
        if bname not in found:
            found[bname] = top_tns
    return sorted(found.items(), key=lambda kv: kv[0])


def _is_target_up_to_date(src_path: Path, bin_path: Path, shared_mtime: float) -> bool:
    """Return True if bin_path exists and is newer than src_path and its local dependencies."""
    if not bin_path.is_file():
        return False
    st = bin_path.stat()
    if st.st_size == 0:
        return False
    bin_mtime = st.st_mtime
    if bin_mtime < shared_mtime:
        return False
    if bin_mtime < src_path.stat().st_mtime:
        return False
    prog_root = (REPO_ROOT / "lama_os" / "programs").resolve()
    src_dir = src_path.resolve().parent
    if src_dir != prog_root and src_dir.is_dir():
        for ext in ("*.tns", "*.tnsx", "*.tcss", "*.asm"):
            for dep in src_dir.rglob(ext):
                if dep.stat().st_mtime > bin_mtime:
                    return False
    return True


def _get_shared_libs_mtime() -> float:
    lib_dir = REPO_ROOT / "lama_os" / "programs" / "lib"
    latest = 0.0
    if lib_dir.is_dir():
        for ext in ("*.tns", "*.tnsx", "*.tcss"):
            for dep in lib_dir.rglob(ext):
                mt = dep.stat().st_mtime
                if mt > latest:
                    latest = mt
    return latest


def _compile_tns_task(
    args: Tuple[str, str, str, str, bool, bool, bool]
) -> Tuple[str, int, float, Optional[str], str]:
    """Worker entrypoint: compile a single .tns file to .asm + .bin."""
    label, src_path, asm_path, bin_path, is_program, debug, use_spinner = args
    t0 = time.perf_counter()
    capture = not use_spinner and not debug
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    try:
        if str(REPO_ROOT) not in sys.path:
            sys.path.insert(0, str(REPO_ROOT))
        from tensorlang.driver.compiler import TensorLangCompiler

        Path(asm_path).parent.mkdir(parents=True, exist_ok=True)
        Path(bin_path).parent.mkdir(parents=True, exist_ok=True)
        comp = TensorLangCompiler()
        if capture:
            with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
                comp.compile(
                    source_file=src_path,
                    output_asm=asm_path,
                    output_bin=bin_path,
                    debug=debug,
                    is_kernel=not is_program,
                    use_spinner=False,
                )
        else:
            comp.compile(
                source_file=src_path,
                output_asm=asm_path,
                output_bin=bin_path,
                debug=debug,
                is_kernel=not is_program,
                use_spinner=use_spinner,
            )
        if not Path(bin_path).is_file():
            extra = (out_buf.getvalue() + "\n" + err_buf.getvalue()).strip()
            return (label, 0, time.perf_counter() - t0, f"Compilation failed for {src_path}", extra)
        sz = Path(bin_path).stat().st_size
        extra = (out_buf.getvalue() + "\n" + err_buf.getvalue()).strip()
        return (label, sz, time.perf_counter() - t0, None, extra)
    except Exception as exc:
        extra = (out_buf.getvalue() + "\n" + err_buf.getvalue()).strip()
        return (label, 0, time.perf_counter() - t0, f"{type(exc).__name__}: {exc}", extra)


def assemble_nasm(src_asm: Path, out_bin: Path) -> int:
    out_bin.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        ["nasm", "-f", "bin", str(src_asm), "-o", str(out_bin)],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"NASM failed on {src_asm}:\n{proc.stderr}")
    return out_bin.stat().st_size


def update_single_program(
    image_path: Path,
    prog_name: str,
    build_dir: Path,
    debug: bool = False,
    use_spinner: bool = True,
) -> int:
    prog_root = REPO_ROOT / "lama_os" / "programs"
    clean_name = Path(prog_name).stem.lower()
    src = prog_root / clean_name / f"{clean_name}.tns"
    if not src.is_file():
        src = prog_root / f"{clean_name}.tns"
    if not src.is_file():
        print(f"[ERROR] Program source not found for '{prog_name}'", file=sys.stderr)
        return 1

    asm_out = build_dir / "asm" / f"{clean_name}.asm"
    bin_out = build_dir / "bin" / f"{clean_name}.bin"
    label = f"/BIN/{clean_name.upper()}.BIN"
    _, sz, dt, err, extra = _compile_tns_task(
        (label, str(src), str(asm_out), str(bin_out), True, debug, use_spinner and not debug)
    )
    if err:
        print(f"[ERROR] {err}", file=sys.stderr)
        if extra:
            print(extra, file=sys.stderr)
        return 1

    if not image_path.is_file():
        print(f"[ERROR] Disk image {image_path} does not exist yet; run full build first.", file=sys.stderr)
        return 1

    img = FAT12Image.from_file(image_path)
    img.mkdir("/BIN")
    raw_bytes = bin_out.read_bytes()
    packed_bytes, _ = pack_tlx1_bytes(raw_bytes)
    img.upsert_file(label, packed_bytes)
    report = img.fsck()
    if not report.ok:
        print(f"[ERROR] FAT12 fsck failed: {report.errors}", file=sys.stderr)
        return 1
    img.save(image_path)
    print(f"[OK] Updated {label} ({sz} bytes in {dt:.2f}s) -> {image_path}")
    return 0


def build_full_image(
    image_path: Path,
    build_dir: Path,
    *,
    workers: int = 0,
    debug: bool = False,
    max_used_percent: float = 40.0,
    preserve_user: bool = False,
    use_spinner: bool = True,
    force: bool = False,
) -> int:
    t_start = time.perf_counter()
    asm_dir = build_dir / "asm"
    bin_dir = build_dir / "bin"
    asm_dir.mkdir(parents=True, exist_ok=True)
    bin_dir.mkdir(parents=True, exist_ok=True)

    saved_user_files: Dict[str, bytes] = {}
    if preserve_user and image_path.is_file():
        try:
            old_img = FAT12Image.from_file(image_path)
            saved_user_files = old_img.extract_user_files(("/HOME", "/SRC"))
        except Exception:
            saved_user_files = {}

    # 1. Bootloader
    boot_src = REPO_ROOT / "lama_os" / "bootloader" / "boot.asm"
    boot_bin = bin_dir / "boot.bin"
    boot_sz = assemble_nasm(boot_src, boot_bin)
    if boot_sz != 512:
        print(f"[ERROR] boot.bin must be 512 bytes, got {boot_sz}", file=sys.stderr)
        return 1

    # 2. Gather compilation tasks: Kernel + SYSUI + SYSNET + all userland .tns programs
    tasks: List[Tuple[str, str, str, str, bool, bool, bool]] = []
    guest_targets: Dict[str, Path] = {}

    kernel_src = REPO_ROOT / "lama_os" / "kernel" / "kernel.tns"
    kernel_bin = bin_dir / "kernel.bin"
    tasks.append(("/KERNEL.BIN", str(kernel_src), str(asm_dir / "kernel.asm"), str(kernel_bin), False, debug, False))
    guest_targets["/KERNEL.BIN"] = kernel_bin

    sysui_src = REPO_ROOT / "lama_os" / "sysui" / "sysui.tns"
    if sysui_src.is_file():
        sysui_bin = bin_dir / "sysui.bin"
        tasks.append(("/SYS/SYSUI.BIN", str(sysui_src), str(asm_dir / "sysui.asm"), str(sysui_bin), True, debug, False))
        guest_targets["/SYS/SYSUI.BIN"] = sysui_bin

    sysnet_src = REPO_ROOT / "lama_os" / "sysnet" / "sysnet.tns"
    if sysnet_src.is_file():
        sysnet_bin = bin_dir / "sysnet.bin"
        tasks.append(("/SYS/SYSNET.BIN", str(sysnet_src), str(asm_dir / "sysnet.asm"), str(sysnet_bin), True, debug, False))
        guest_targets["/SYS/SYSNET.BIN"] = sysnet_bin

    prog_root = REPO_ROOT / "lama_os" / "programs"
    for bin_name, src_path in discover_program_sources(prog_root):
        stem = src_path.stem.lower()
        p_bin = bin_dir / f"{stem}.bin"
        p_asm = asm_dir / f"{stem}.asm"
        g_path = f"/BIN/{bin_name}"
        tasks.append((g_path, str(src_path), str(p_asm), str(p_bin), True, debug, False))
        guest_targets[g_path] = p_bin

    # Check if LASM is pure ASM (lasm/lasm.tns vs lasm/main.asm)
    lasm_tns = prog_root / "lasm" / "lasm.tns"
    lasm_asm_only = prog_root / "lasm" / "main.asm"
    if not lasm_tns.is_file() and lasm_asm_only.is_file():
        lasm_bin = bin_dir / "lasm.bin"
        assemble_nasm(lasm_asm_only, lasm_bin)
        guest_targets["/BIN/LASM.BIN"] = lasm_bin

    max_workers = workers if workers > 0 else min(8, (os.cpu_count() or 4))
    total = len(tasks)
    shared_mtime = _get_shared_libs_mtime()
    cached_tasks: List[Tuple[str, str, int]] = []
    pending_tasks: List[Tuple[str, str, str, str, bool, bool, bool]] = []
    for task in tasks:
        label, src_path, _asm_path, bin_path = task[0], task[1], task[2], task[3]
        if not force and _is_target_up_to_date(Path(src_path), Path(bin_path), shared_mtime):
            cached_tasks.append((label, Path(src_path).name, Path(bin_path).stat().st_size))
        else:
            pending_tasks.append(task)

    print(
        f"[BUILD] {len(pending_tasks)} to compile, {len(cached_tasks)} cached "
        f"({total} total, {max_workers} workers)...",
        flush=True,
    )

    spinner = _ParallelBuildSpinner(total=total, enabled=(use_spinner and not debug))
    failures: List[str] = []
    sizes: Dict[str, int] = {}

    for label, src_name, sz in cached_tasks:
        sizes[label] = sz
        spinner.mark_done(label, src_name, sz, 0.0, None, cached=True)

    if pending_tasks:
        with concurrent.futures.ProcessPoolExecutor(max_workers=max_workers) as pool:
            future_to_src = {pool.submit(_compile_tns_task, task): Path(task[1]).name for task in pending_tasks}
            spinner.start(list(future_to_src.values()))
            try:
                for fut in concurrent.futures.as_completed(future_to_src):
                    src_name = future_to_src[fut]
                    label, sz, dt, err, extra = fut.result()
                    if err:
                        failures.append(f"{label}: {err}")
                    else:
                        sizes[label] = sz
                    spinner.mark_done(label, src_name, sz, dt, err, extra_output=extra)
            finally:
                spinner.stop()

    if failures:
        print(f"\n[ERROR] {len(failures)} target(s) failed to compile.", file=sys.stderr)
        return 1

    if sizes.get("/KERNEL.BIN", 0) > 65536:
        print(
            f"[ERROR] KERNEL.BIN ({sizes['/KERNEL.BIN']} B) exceeds 64 KB Real-Mode segment limit!",
            file=sys.stderr,
        )
        return 1

    # 3. Assemble Hierarchical FAT12 1.44 MB Image
    img = FAT12Image()
    img.write_boot_sector(boot_bin.read_bytes())
    for d in ("/BIN", "/SYS", "/ETC", "/DOC", "/SRC", "/HOME"):
        img.mkdir(d)

    for g_path, host_bin in sorted(guest_targets.items()):
        payload = host_bin.read_bytes()
        if g_path.startswith("/BIN/"):
            payload, _ = pack_tlx1_bytes(payload)
        img.upsert_file(g_path, payload)

    disk_root = REPO_ROOT / "lama_os" / "disk_root"
    if disk_root.is_dir():
        img.add_host_dir("/", disk_root)

    settings_cfg = REPO_ROOT / "lama_os" / "settings.cfg"
    if settings_cfg.is_file():
        img.upsert_file("/ETC/SETTINGS.CFG", settings_cfg.read_bytes())

    if saved_user_files:
        img.apply_overlay(saved_user_files)

    report = img.fsck()
    if not report.ok:
        print(f"[ERROR] FAT12 fsck failed: {report.errors}", file=sys.stderr)
        return 1

    img.save(image_path)

    used_clusters = DATA_CLUSTERS - img.free_clusters_count()
    used_pct = (used_clusters * 100.0) / DATA_CLUSTERS
    elapsed = time.perf_counter() - t_start
    print(
        f"[OK] Built {image_path} in {elapsed:.2f}s | "
        f"KERNEL={sizes.get('/KERNEL.BIN', 0)} B | "
        f"Targets={len(guest_targets)} | "
        f"Used={used_clusters}/{DATA_CLUSTERS} clusters ({used_pct:.1f}%, budget <= {max_used_percent:.1f}%)"
    )
    if max_used_percent > 0 and used_pct > max_used_percent:
        print(
            f"[WARN] Disk usage {used_pct:.1f}% exceeds target {max_used_percent:.1f}%!",
            file=sys.stderr,
        )
        return 2
    return 0


def main() -> int:
    _ensure_utf8_stdio()
    ap = argparse.ArgumentParser(description="Build LamaOS v5.0 hierarchical FAT12 image.")
    ap.add_argument("-o", "--output", default=str(REPO_ROOT / "os-image.img"), help="Output .img path")
    ap.add_argument("--build-dir", default=str(REPO_ROOT / "build"), help="Intermediate build directory")
    ap.add_argument("-j", "--workers", type=int, default=0, help="Parallel worker processes")
    ap.add_argument("--debug", action="store_true", help="Enable compiler debug comments")
    ap.add_argument("--update", default="", help="Hot-update a single program into existing image")
    ap.add_argument("--preserve-user", action="store_true", help="Preserve /HOME and /SRC from existing image")
    ap.add_argument("--force", "--rebuild", action="store_true", help="Force full recompile ignoring cached .bin files")
    ap.add_argument("--no-spinner", action="store_true", help="Disable animated compilation spinner")
    ap.add_argument(
        "--max-used-percent",
        type=float,
        default=40.0,
        help="Maximum allowed floppy cluster usage percentage (0 to disable check)",
    )
    args = ap.parse_args()

    use_spinner = not args.no_spinner
    if args.update:
        return update_single_program(
            Path(args.output),
            args.update,
            Path(args.build_dir),
            debug=args.debug,
            use_spinner=use_spinner,
        )
    return build_full_image(
        Path(args.output),
        Path(args.build_dir),
        workers=args.workers,
        debug=args.debug,
        max_used_percent=args.max_used_percent,
        preserve_user=args.preserve_user,
        use_spinner=use_spinner,
        force=args.force,
    )


if __name__ == "__main__":
    raise SystemExit(main())
