import argparse
import base64
import code
import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from typing import Optional, Tuple
from flask import Flask, Response, jsonify, request, send_from_directory

from web_ide.services.auth import (
    AUTH_HEADER,
    SESSION_TOKEN,
    check_request_auth,
    get_session_token,
    inject_auth_token_html,
    require_auth,
    resolve_jailed_path,
    validate_origin_request,
)
from web_ide.services.fat12_sync import (
    decode_files_map_payload,
    extract_guest_user_files,
    reapply_cached_overlay_to_image,
    sync_floppy_differential,
    upsert_binary_into_image,
)
from web_ide.services.pkg_repo import register_pkg_repo_routes
from web_ide.services.repl_sandbox import DEFAULT_REPL_TIMEOUT, execute_repl_snippet

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
ICONS_DIR = os.path.join(ROOT_DIR, "icons")
EXT_SUPPORT_DIR = os.path.join(ROOT_DIR, "tensorlang-support")
STATIC_V86_DIR = os.path.join(ROOT_DIR, "tensorlang", "static", "v86")
STATIC_MONACO_DIR = os.path.join(ROOT_DIR, "tensorlang", "static", "monaco")
STATIC_JS_DIR = os.path.join(os.path.dirname(__file__), "static", "js")
TEMPLATES_DIR = os.path.join(os.path.dirname(__file__), "templates")
OS_IMAGE = os.path.join(ROOT_DIR, "os-image.img")
LAMA_OS_DIR = os.path.join(ROOT_DIR, "lama_os")

# Global re-entrant mutex serializing all builds and os-image.img mutations
BUILD_LOCK = threading.RLock()

app = Flask(__name__)
app.config.setdefault("TL_SESSION_TOKEN", SESSION_TOKEN)
app.config.setdefault("TESTING_DISABLE_AUTH", False)

register_pkg_repo_routes(app, ROOT_DIR)


@app.before_request
def _enforce_same_origin_on_api():
    """Reject cross-origin requests carrying a mismatched Origin header on API routes."""
    if request.path.startswith("/api/"):
        origin_ok, origin_err = validate_origin_request(request)
        if not origin_ok:
            return jsonify({"ok": False, "error": origin_err}), 403


_LSP_INDEX_CACHE = {"data": None, "ts": 0.0}
_DEBUG_MAP_CACHE = {}
_PYTHON_REPL_LOCALS = {"__name__": "__main__"}
_PYTHON_REPL_CONSOLE = code.InteractiveConsole(locals=_PYTHON_REPL_LOCALS)

# Match VS Code Explorer tree: include .vscode, build, docs, icons, lama_os, tensorlang, tests
EXCLUDED_DIRS = {
    ".git",
    "__pycache__",
    "node_modules",
    "venv",
    ".venv",
    ".pytest_cache",
}

BINARY_EXTENSIONS = (".bin", ".img", ".o", ".pyc", ".wasm")

_BUILD_TOOLS_CHECKED = False


def _resolve_mcopy_bin() -> str:
    if os.name == "nt":
        msys_mcopy = r"C:\msys64\mingw64\bin\mcopy.exe"
        if os.path.isfile(msys_mcopy):
            return msys_mcopy
    return "mcopy"


MCOPY_BIN = _resolve_mcopy_bin()


def ensure_build_tools():
    """Ensure nasm, mtools, dosfstools, and make are installed for compiling .tns files."""
    global _BUILD_TOOLS_CHECKED
    if _BUILD_TOOLS_CHECKED:
        return True
    try:
        subprocess.run(["nasm", "-v"], capture_output=True, check=True)
        subprocess.run([MCOPY_BIN, "--version"], capture_output=True, check=True)
        _BUILD_TOOLS_CHECKED = True
        return True
    except Exception:
        if os.name == "nt":
            _BUILD_TOOLS_CHECKED = True
            return False
        try:
            subprocess.run(["apt-get", "update"], capture_output=True)
            subprocess.run(
                [
                    "apt-get",
                    "install",
                    "-y",
                    "--no-install-recommends",
                    "nasm",
                    "mtools",
                    "dosfstools",
                    "make",
                ],
                capture_output=True,
            )
            _BUILD_TOOLS_CHECKED = True
            return True
        except Exception:
            return False


def is_visible_project_file(rel_path: str) -> bool:
    rel_norm = rel_path.replace("\\", "/").lstrip("/")
    if rel_norm.startswith("tensorlang/static/"):
        return False
    parts = rel_norm.split("/")
    if any(p in EXCLUDED_DIRS or p.startswith(".pytest") for p in parts[:-1]):
        return False
    basename = parts[-1]
    if basename in {".DS_Store", "vga_test_dump.bin"}:
        return False
    if rel_norm in {"package.json", "metadata.json", "requirements.txt"}:
        return False
    if basename.endswith(".pyc"):
        return False
    return True


def get_project_files():
    """Return all project files and directories across the workspace for the VS Code Explorer."""
    files = []
    folders = set()
    for dirpath, dirnames, filenames in os.walk(ROOT_DIR):
        rel_dir = os.path.relpath(dirpath, ROOT_DIR).replace("\\", "/")
        if rel_dir == ".":
            rel_dir = ""

        filtered_dirs = []
        for d in dirnames:
            if d in EXCLUDED_DIRS or d.startswith(".pytest"):
                continue
            if rel_dir == "tensorlang" and d == "static":
                continue
            filtered_dirs.append(d)
            folder_rel = f"{rel_dir}/{d}" if rel_dir else d
            folders.add(folder_rel)

        dirnames[:] = sorted(filtered_dirs, key=lambda s: s.lower())

        for fn in sorted(filenames, key=lambda s: s.lower()):
            full_p = os.path.join(dirpath, fn)
            rel_p = os.path.relpath(full_p, ROOT_DIR).replace("\\", "/")
            if is_visible_project_file(rel_p):
                try:
                    size = os.path.getsize(full_p)
                except OSError:
                    size = 0
                files.append({"path": rel_p, "size": size})

    return files, sorted(folders, key=lambda s: s.lower())


def format_binary_preview(full_path: str, rel_path: str) -> str:
    """Format a hex dump preview when opening .bin or .img files in Monaco."""
    try:
        size = os.path.getsize(full_path)
        with open(full_path, "rb") as f:
            head = f.read(2048)
        lines = [
            f"# Бинарный файл: {rel_path} ({size} байт)",
            f"# Первые {len(head)} байт (Hex + ASCII Preview):",
            "",
        ]
        for offset in range(0, len(head), 16):
            chunk = head[offset : offset + 16]
            hex_part = " ".join(f"{b:02X}" for b in chunk)
            ascii_part = "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)
            lines.append(f"{offset:08X}  {hex_part:<47}  |{ascii_part}|")
        if size > len(head):
            lines.append(f"\n# ... ещё {size - len(head)} байт ...")
        return "\n".join(lines)
    except Exception as e:
        return f"# Не удалось прочитать бинарный файл: {e}"


def _discover_api_dependents(api_mod: str) -> list[str]:
    """Find LamaOS programs importing ``api.<api_mod>``."""
    progs_dir = os.path.join(ROOT_DIR, "lama_os", "programs")
    if not os.path.isdir(progs_dir):
        return []
    pat = re.compile(rf"^\s*(?:from\s+api\.{re.escape(api_mod)}\s+import|import\s+api\.{re.escape(api_mod)}\b)", re.MULTILINE)
    dependents = []
    for entry in sorted(os.listdir(progs_dir)):
        cand = os.path.join(progs_dir, entry, f"{entry}.tns")
        if os.path.isfile(cand):
            try:
                with open(cand, "r", encoding="utf-8", errors="replace") as fh:
                    src = fh.read()
                if pat.search(src):
                    dependents.append(entry)
            except OSError:
                pass
    return dependents


def infer_program_target(rel_path: str, fallback_program: str = "test"):
    """Determine which LamaOS target(s) should be rebuilt on disk when ``rel_path`` is saved."""
    norm = rel_path.replace("\\", "/").lstrip("/")
    if norm.endswith(".py"):
        return (None, None)
    if norm == "lama_os/programs/library.tns" or norm.startswith("lama_os/programs/lib/"):
        return ("all", "all")
    m_sub = re.match(r"^lama_os/programs/([^/]+)/", norm)
    if m_sub:
        return ("program", m_sub.group(1))
    m_root = re.match(r"^lama_os/programs/([^/.]+)\.tns$", norm)
    if m_root:
        return ("program", m_root.group(1))
    if norm == "lama_os/settings.cfg":
        return ("settings_cfg", "settings.cfg")
    if norm.startswith("lama_os/kernel/") or norm.startswith("lama_os/drivers/"):
        return ("kernel", "kernel")
    if norm.startswith("lama_os/sysui/"):
        sysui_main = os.path.join(ROOT_DIR, "lama_os", "sysui", "sysui.tns")
        if os.path.isfile(sysui_main):
            return ("sysui", "sysui")
        return ("program", "gui")
    if norm.startswith("lama_os/sysnet/"):
        sysnet_main = os.path.join(ROOT_DIR, "lama_os", "sysnet", "sysnet.tns")
        if os.path.isfile(sysnet_main):
            return ("sysnet", "sysnet")
        return ("program", "browser")
    m_api = re.match(r"^lama_os/api/([^/.]+)\.tns$", norm)
    if m_api:
        mod_name = m_api.group(1)
        if mod_name == "__init__":
            return ("program", fallback_program or "test")
        return ("api", mod_name)
    m_ex = re.match(r"^examples_os/([^/]+)/", norm)
    if m_ex:
        return ("example_os", m_ex.group(1))
    return (None, None)


def _resolve_program_source(target: str) -> str:
    cand_sub = os.path.join(ROOT_DIR, "lama_os", "programs", target, f"{target}.tns")
    if os.path.isfile(cand_sub):
        return cand_sub
    return os.path.join(ROOT_DIR, "lama_os", "programs", f"{target}.tns")


def _inject_file_into_os_image(host_file_path: str, fat_dest: str) -> Tuple[bool, str]:
    """Inject ``host_file_path`` into ``OS_IMAGE`` via ``FAT12Image.upsert_file``, with ``mcopy`` fallback."""
    with open(host_file_path, "rb") as fh:
        payload = fh.read()
    try:
        _, norm_dest = upsert_binary_into_image(OS_IMAGE, fat_dest, payload)
        return True, norm_dest
    except Exception as fat_exc:
        try:
            res = subprocess.run(
                [MCOPY_BIN, "-o", "-i", OS_IMAGE, host_file_path, fat_dest],
                cwd=ROOT_DIR,
                capture_output=True,
                text=True,
                timeout=30,
            )
            if res.returncode == 0:
                return True, fat_dest
            raw_err = (res.stdout or "") + ("\n" + res.stderr if res.stderr else "")
            return False, raw_err.strip() or str(fat_exc)
        except Exception:
            return False, str(fat_exc)


_LAST_COMPILER_MTIME = 0.0


def _ensure_fresh_compiler_modules():
    """Reload tensorlang compiler/runtime modules if any .py file in tensorlang/ changed on disk."""
    global _LAST_COMPILER_MTIME
    tl_dir = os.path.join(ROOT_DIR, "tensorlang")
    latest_mtime = 0.0
    for dirpath, dirnames, filenames in os.walk(tl_dir):
        if "__pycache__" in dirpath or "static" in dirpath:
            continue
        for fn in filenames:
            if (fn.endswith(".py") or fn.endswith(".asm")) and fn != "web_preview.py":
                try:
                    mt = os.path.getmtime(os.path.join(dirpath, fn))
                    if mt > latest_mtime:
                        latest_mtime = mt
                except OSError:
                    pass
    if _LAST_COMPILER_MTIME > 0.0 and latest_mtime > _LAST_COMPILER_MTIME:
        for mod_name in list(sys.modules.keys()):
            if mod_name == "tensorlang" or (
                mod_name.startswith("tensorlang.") and mod_name != "tensorlang.web_preview"
            ):
                sys.modules.pop(mod_name, None)
    _LAST_COMPILER_MTIME = max(_LAST_COMPILER_MTIME, latest_mtime)


def _index_tns_definitions(primary_src_path: str) -> dict:
    """Build symbol -> (rel_file, line_no) lookup for ``primary_src_path`` and LamaOS modules."""
    sym_map = {}

    def _scan_file(full_p: str, mod_prefix: Optional[str] = None):
        if not os.path.isfile(full_p):
            return
        rel_p = os.path.relpath(full_p, ROOT_DIR).replace("\\", "/")
        try:
            with open(full_p, "r", encoding="utf-8", errors="replace") as fh:
                lines = fh.readlines()
        except OSError:
            return
        cur_class = None
        class_indent = 0
        main_call_line = 1
        for idx, raw_ln in enumerate(lines, start=1):
            stripped = raw_ln.lstrip()
            indent = len(raw_ln) - len(stripped)
            if not stripped or stripped.startswith("#"):
                continue
            if cur_class is not None and indent <= class_indent and not stripped.startswith("def "):
                cur_class = None
            m_cls = re.match(r"^class\s+([A-Za-z_]\w*)", stripped)
            if m_cls and indent == 0:
                cur_class = m_cls.group(1)
                class_indent = indent
                sym_map.setdefault(cur_class, (rel_p, idx))
                continue
            m_def = re.match(r"^def\s+([A-Za-z_]\w*)\s*\(", stripped)
            if m_def:
                fn = m_def.group(1)
                if cur_class and indent > class_indent:
                    keys = [f"user_func_{cur_class}_{fn}"]
                    if mod_prefix:
                        keys.insert(0, f"user_func_{mod_prefix}_{cur_class}_{fn}")
                else:
                    keys = [f"user_func_{fn}"]
                    if mod_prefix:
                        keys.insert(0, f"user_func_{mod_prefix}_{fn}")
                for k in keys:
                    sym_map.setdefault(k, (rel_p, idx))
                continue
            if indent == 0 and stripped.startswith("main("):
                main_call_line = idx

        if mod_prefix is None:
            sym_map["program_start"] = (rel_p, 1)
            sym_map["kernel_start"] = (rel_p, 1)
            sym_map["main"] = (rel_p, main_call_line)

    _scan_file(primary_src_path, mod_prefix=None)
    for sub_dir in ("api", "kernel", "drivers", os.path.join("programs", "lib"), "sysui", "sysnet"):
        folder = os.path.join(LAMA_OS_DIR, sub_dir)
        if not os.path.isdir(folder):
            continue
        for root_d, _, files in os.walk(folder):
            for fn in sorted(files):
                if fn.endswith(".tns"):
                    mod_stem = os.path.splitext(fn)[0]
                    _scan_file(os.path.join(root_d, fn), mod_prefix=mod_stem)
    return sym_map


def build_source_debug_map(app_name: str, *, compile_if_missing: bool = True) -> Optional[dict]:
    """Generate a source-line debug map mapping 16-bit ASM offsets to ``.tns`` line numbers."""
    clean = (app_name or "").strip().lower()
    if clean.endswith(".bin") or clean.endswith(".tns"):
        clean = os.path.splitext(clean)[0]
    if not re.match(r"^[a-z0-9_-]{1,32}$", clean):
        raise ValueError(f"Invalid application identifier: {app_name!r}")

    if clean == "kernel":
        src_path = os.path.join(ROOT_DIR, "lama_os", "kernel", "kernel.tns")
        asm_path = os.path.join(ROOT_DIR, "build", "asm", "kernel.asm")
        is_kernel = True
        org = 0x0000
    elif clean in ("sysui", "sysnet"):
        src_path = os.path.join(ROOT_DIR, "lama_os", clean, f"{clean}.tns")
        if not os.path.isfile(src_path):
            src_path = _resolve_program_source("gui" if clean == "sysui" else "browser")
        asm_path = os.path.join(ROOT_DIR, "build", "asm", f"{clean}.asm")
        is_kernel = False
        org = 0x0000
    else:
        src_path = _resolve_program_source(clean)
        asm_path = os.path.join(ROOT_DIR, "build", "asm", f"{clean}.asm")
        is_kernel = False
        org = 0x0000

    if not os.path.isfile(src_path):
        return None

    with BUILD_LOCK:
        if not os.path.isfile(asm_path) and compile_if_missing:
            _ensure_fresh_compiler_modules()
            from tensorlang.compiler import TensorLangCompiler

            os.makedirs(os.path.dirname(asm_path), exist_ok=True)
            compiler = TensorLangCompiler(opt_level=1)
            compiler.compile(
                src_path,
                output_asm=asm_path,
                output_bin=None,
                debug=False,
                is_kernel=is_kernel,
                use_spinner=False,
            )

        if not os.path.isfile(asm_path):
            return None

        asm_mtime = os.path.getmtime(asm_path)
        src_mtime = os.path.getmtime(src_path)
        cached = _DEBUG_MAP_CACHE.get(clean)
        if cached and cached.get("mtime") == (asm_mtime, src_mtime):
            return cached["data"]

        with open(asm_path, "r", encoding="utf-8", errors="replace") as fh:
            asm_lines = fh.readlines()

        # Try exact NASM listing offsets first; fall back to deterministic instruction stride if NASM unavailable
        line_offsets: dict[int, int] = {}
        map_dir = os.path.join(ROOT_DIR, "build", "map")
        os.makedirs(map_dir, exist_ok=True)
        lst_path = os.path.join(map_dir, f"{clean}.lst")
        fd_tmp, tmp_bin = tempfile.mkstemp(prefix=f".dbg_{clean}_", suffix=".bin", dir=map_dir)
        os.close(fd_tmp)
        try:
            res = subprocess.run(
                ["nasm", "-f", "bin", "-l", lst_path, "-o", tmp_bin, asm_path],
                cwd=ROOT_DIR,
                capture_output=True,
                text=True,
                timeout=20,
            )
            if res.returncode == 0 and os.path.isfile(lst_path):
                lst_re = re.compile(r"^\s*(\d+)\s+([0-9A-Fa-f]{8})\s+([0-9A-Fa-f]{2,})")
                with open(lst_path, "r", encoding="utf-8", errors="replace") as lfh:
                    for lline in lfh:
                        m = lst_re.match(lline)
                        if m:
                            asm_ln_no = int(m.group(1))
                            line_offsets.setdefault(asm_ln_no, int(m.group(2), 16))
        except Exception:
            pass
        finally:
            if os.path.exists(tmp_bin):
                try:
                    os.remove(tmp_bin)
                except OSError:
                    pass

        sym_defs = _index_tns_definitions(src_path)
        rel_src = os.path.relpath(src_path, ROOT_DIR).replace("\\", "/")
        rel_asm = os.path.relpath(asm_path, ROOT_DIR).replace("\\", "/")

        cur_symbol = "program_start"
        cur_file = rel_src
        cur_tns_line = 1
        est_offset = org

        symbols_out = []
        entries_out = []
        offset_to_line = {}

        label_re = re.compile(r"^([A-Za-z_.$][\w.$]*):")
        src_comment_re = re.compile(r";\s*(?:line|tns)\s+(\d+)", re.IGNORECASE)

        for asm_idx, raw_asm in enumerate(asm_lines, start=1):
            stripped = raw_asm.strip()
            if not stripped:
                continue
            m_org = re.match(r"^\[ORG\s+(0x[0-9A-Fa-f]+|\d+)\]", stripped, re.IGNORECASE)
            if m_org:
                org = int(m_org.group(1), 0)
                est_offset = org
                continue

            m_lbl = label_re.match(stripped)
            if m_lbl:
                lbl = m_lbl.group(1)
                if not lbl.startswith(".") and not lbl.endswith("_fptr") and not lbl.endswith("_exit"):
                    base_lbl = lbl
                    if base_lbl in sym_defs:
                        cur_file, cur_tns_line = sym_defs[base_lbl]
                        cur_symbol = base_lbl
                        lbl_off = line_offsets.get(asm_idx, est_offset)
                        symbols_out.append(
                            {
                                "symbol": base_lbl,
                                "offset": lbl_off,
                                "hex_offset": f"0x{lbl_off:04X}",
                                "asm_line": asm_idx,
                                "file": cur_file,
                                "line": cur_tns_line,
                            }
                        )
                continue

            m_c = src_comment_re.search(stripped)
            if m_c:
                cur_tns_line = int(m_c.group(1))

            if stripped.startswith(";") or stripped.startswith("[") or stripped.lower().startswith("section "):
                continue

            off = line_offsets.get(asm_idx)
            if off is None:
                off = est_offset
                est_offset += 3
            else:
                est_offset = off + 2

            hex_key = f"0x{off:04X}"
            if hex_key not in offset_to_line:
                rec = {
                    "offset": off,
                    "hex_offset": hex_key,
                    "asm_line": asm_idx,
                    "file": cur_file,
                    "line": cur_tns_line,
                    "symbol": cur_symbol,
                }
                entries_out.append(rec)
                offset_to_line[hex_key] = {
                    "file": cur_file,
                    "line": cur_tns_line,
                    "asm_line": asm_idx,
                    "symbol": cur_symbol,
                }

        debug_map = {
            "ok": True,
            "app": clean,
            "org": org,
            "source_file": rel_src,
            "asm_file": rel_asm,
            "symbols": symbols_out,
            "entries": entries_out,
            "offset_to_line": offset_to_line,
        }
        try:
            debug_json_path = os.path.join(map_dir, f"{clean}.debug.json")
            with open(debug_json_path, "w", encoding="utf-8") as jfh:
                json.dump(debug_map, jfh, ensure_ascii=False, indent=2)
        except OSError:
            pass

        _DEBUG_MAP_CACHE[clean] = {"mtime": (asm_mtime, src_mtime), "data": debug_map}
        return debug_map


def run_disk_update_for_target(kind: str, target: str, fallback_program: str = "test"):
    """Compile and inject the updated binary/config into ``os-image.img`` under ``BUILD_LOCK``."""
    with BUILD_LOCK:
        ensure_build_tools()
        t0 = time.time()

        if kind == "api":
            dependents = _discover_api_dependents(target)
            if fallback_program and fallback_program in dependents:
                targets_to_build = [fallback_program] + [p for p in dependents if p != fallback_program][:2]
            elif dependents and len(dependents) <= 3:
                targets_to_build = dependents
            elif dependents:
                targets_to_build = [dependents[0]]
                if fallback_program and fallback_program != dependents[0]:
                    pkg_src = _resolve_program_source(fallback_program)
                    if os.path.isfile(pkg_src):
                        targets_to_build.append(fallback_program)
            else:
                targets_to_build = [fallback_program or "test"]

            msgs = []
            all_ok = True
            for prog_name in targets_to_build:
                ok_one, out_one, _ = run_disk_update_for_target("program", prog_name)
                msgs.append(out_one)
                if not ok_one:
                    all_ok = False
                    break
            elapsed_ms = int((time.time() - t0) * 1000)
            return all_ok, "\n".join(msgs), elapsed_ms

        if kind in ("program", "kernel", "example_os", "sysui", "sysnet"):
            _ensure_fresh_compiler_modules()
            from tensorlang.compiler import TensorLangCompiler

            if kind == "kernel":
                src_path = os.path.join(ROOT_DIR, "lama_os", "kernel", "kernel.tns")
                asm_path = os.path.join(ROOT_DIR, "build", "asm", "kernel.asm")
                bin_path = os.path.join(ROOT_DIR, "build", "bin", "kernel.bin")
                fat_dest = "::KERNEL.BIN"
                is_kernel = True
                dbg_name = "kernel"
            elif kind == "example_os":
                src_path = os.path.join(ROOT_DIR, "examples_os", target, "kernel.tns")
                asm_path = os.path.join(ROOT_DIR, "build", "asm", f"{target}_kernel.asm")
                bin_path = os.path.join(ROOT_DIR, "build", "bin", f"{target}_kernel.bin")
                fat_dest = "::KERNEL.BIN"
                is_kernel = True
                dbg_name = None
            elif kind in ("sysui", "sysnet"):
                src_path = os.path.join(ROOT_DIR, "lama_os", kind, f"{kind}.tns")
                asm_path = os.path.join(ROOT_DIR, "build", "asm", f"{kind}.asm")
                bin_path = os.path.join(ROOT_DIR, "build", "bin", f"{kind}.bin")
                fat_dest = f"::{kind.upper()}.BIN"
                is_kernel = False
                dbg_name = kind
            else:
                src_path = _resolve_program_source(target)
                asm_path = os.path.join(ROOT_DIR, "build", "asm", f"{target}.asm")
                bin_path = os.path.join(ROOT_DIR, "build", "bin", f"{target}.bin")
                fat_dest = f"::{target.upper()}.BIN"
                is_kernel = False
                dbg_name = target

            os.makedirs(os.path.dirname(asm_path), exist_ok=True)
            os.makedirs(os.path.dirname(bin_path), exist_ok=True)

            try:
                compiler = TensorLangCompiler(opt_level=1)
                compiler.compile(
                    src_path,
                    output_asm=asm_path,
                    output_bin=bin_path,
                    debug=False,
                    is_kernel=is_kernel,
                    use_spinner=False,
                )
            except Exception as e:
                elapsed_ms = int((time.time() - t0) * 1000)
                tb_text = getattr(e, "python_traceback", None) or str(e)
                clean_out = re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "", tb_text).strip()
                return False, clean_out, elapsed_ms

            if dbg_name:
                try:
                    build_source_debug_map(dbg_name, compile_if_missing=False)
                except Exception:
                    pass

            ok_inj, inj_detail = _inject_file_into_os_image(bin_path, fat_dest)
            elapsed_ms = int((time.time() - t0) * 1000)
            if not ok_inj:
                return False, inj_detail, elapsed_ms
            size = os.path.getsize(bin_path) if os.path.isfile(bin_path) else 0
            msg = f"✓ Скомпилировано: {os.path.basename(bin_path)} ({size} байт) -> {inj_detail} ({elapsed_ms} мс)"
            return True, msg, elapsed_ms

        if kind == "settings_cfg":
            cfg_src = os.path.join(ROOT_DIR, "lama_os", "settings.cfg")
            ok_inj, inj_detail = _inject_file_into_os_image(cfg_src, "::SETTINGS.CFG")
            elapsed_ms = int((time.time() - t0) * 1000)
            if not ok_inj:
                return False, inj_detail, elapsed_ms
            return True, f"✓ Обновлено: SETTINGS.CFG -> {inj_detail} ({elapsed_ms} мс)", elapsed_ms

        if kind == "all":
            if os.path.isfile(OS_IMAGE):
                try:
                    existing_overlay = extract_guest_user_files(OS_IMAGE)
                    if existing_overlay:
                        sync_floppy_differential(OS_IMAGE, files_map=existing_overlay, persist_cache=True)
                except Exception:
                    pass
            cmd = ["make", "all"]
        else:
            return False, "Неизвестная цель сборки", 0

        try:
            res = subprocess.run(
                cmd,
                cwd=ROOT_DIR,
                capture_output=True,
                text=True,
                timeout=120,
            )
            if res.returncode == 0:
                try:
                    reapply_cached_overlay_to_image(OS_IMAGE)
                except Exception:
                    pass
            elapsed_ms = int((time.time() - t0) * 1000)
            raw_out = (res.stdout or "") + ("\n" + res.stderr if res.stderr else "")
            clean_out = re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "", raw_out).strip()
            if res.returncode != 0 and "Traceback (most recent call last):" in clean_out:
                tb_idx = clean_out.find("Traceback (most recent call last):")
                tb_part = clean_out[tb_idx:]
                tb_lines = [
                    ln for ln in tb_part.splitlines()
                    if not ln.strip().startswith("make:") and not ln.strip().startswith("make[")
                ]
                clean_out = "\n".join(tb_lines).strip()
            return res.returncode == 0, clean_out, elapsed_ms
        except Exception as e:
            elapsed_ms = int((time.time() - t0) * 1000)
            return False, str(e), elapsed_ms


def invalidate_lsp_cache():
    _LSP_INDEX_CACHE["data"] = None
    _LSP_INDEX_CACHE["ts"] = 0.0


def _extract_file_symbol_details(rel_path: str, content: str):
    """Extract top-level symbol names and rich metadata (functions, variables, classes) for a .tns or .py file."""
    syms = []
    details = []
    seen = set()
    lines_list = content.splitlines()
    for line_idx, ln in enumerate(lines_list, start=1):
        m_def = re.match(r"^def\s+([a-zA-Z_]\w*)\s*\(([^)]*)\)", ln)
        if m_def:
            name = m_def.group(1)
            params = m_def.group(2).strip()
            if name not in seen:
                seen.add(name)
                syms.append(name)
            pre_Lines = []
            k = line_idx - 2
            while k >= 0:
                prev_s = lines_list[k].strip()
                if prev_s.startswith("#"):
                    pre_Lines.insert(0, lines_list[k])
                    k -= 1
                elif prev_s.startswith("@"):
                    k -= 1
                else:
                    break
            parsed_fn_doc = _parse_doc_comment_or_docstring("\n".join(pre_Lines), "")
            ret_t = "None"
            if parsed_fn_doc["returns"]:
                r_head = re.split(r"\s*[—\-:]\s*", parsed_fn_doc["returns"], maxsplit=1)[0].strip()
                if r_head in ("int", "str", "bool", "float", "None", "any"):
                    ret_t = r_head
            details.append({
                "name": name,
                "kind": "function",
                "params": params,
                "sig": parsed_fn_doc["sig"] or f"def {name}({params}) -> {ret_t}",
                "desc": parsed_fn_doc["desc"],
                "parsedParams": parsed_fn_doc["params"],
                "returns": parsed_fn_doc["returns"] or "None",
                "example": parsed_fn_doc["example"],
                "line": line_idx,
                "file": rel_path,
            })
            continue
        m_cls = re.match(r"^class\s+([a-zA-Z_]\w*)", ln)
        if m_cls:
            name = m_cls.group(1)
            if name not in seen:
                seen.add(name)
                syms.append(name)
            details.append({
                "name": name,
                "kind": "class",
                "params": "",
                "sig": f"class {name}",
                "line": line_idx,
                "file": rel_path,
            })
            continue
        m_from = re.match(r"^from\s+([a-zA-Z_][\w.]*)\s+import\s+(.+)$", ln.split("#", 1)[0].strip())
        if m_from:
            src_mod = m_from.group(1)
            imp_str = m_from.group(2).strip().strip("()")
            if imp_str != "*":
                for raw_item in imp_str.split(","):
                    im = re.match(r"^([a-zA-Z_]\w*)(?:\s+as\s+([a-zA-Z_]\w*))?$", raw_item.strip())
                    if im:
                        orig_name = im.group(1)
                        local_name = im.group(2) or orig_name
                        if local_name not in seen:
                            seen.add(local_name)
                            syms.append(local_name)
                            details.append({
                                "name": local_name,
                                "kind": "function",
                                "params": "",
                                "sig": f"{local_name} (imported from {src_mod})",
                                "line": line_idx,
                                "file": rel_path,
                            })
            continue
        m_var = re.match(r"^([a-zA-Z_]\w*)\s*(?::\s*([a-zA-Z_][\w.\[\], |]*)\s*)?=\s*(.+)$", ln)
        if m_var:
            name = m_var.group(1)
            ann = (m_var.group(2) or "").strip()
            rhs = m_var.group(3).split("#", 1)[0].strip()
            if not ann:
                if rhs.startswith(('"', "'", 'f"', "f'", 'r"', "r'")):
                    ann = "str"
                elif rhs in ("True", "False"):
                    ann = "bool"
                elif re.match(r"^-?\d+\.\d+$", rhs):
                    ann = "float"
                elif re.match(r"^-?\d+$", rhs):
                    ann = "int"
                elif rhs.startswith("["):
                    ann = "list"
                elif rhs.startswith("("):
                    ann = "tuple"
                elif rhs.startswith("{"):
                    ann = "dict | set"
                else:
                    ann = "any"
            if name not in seen:
                seen.add(name)
                syms.append(name)
            details.append({
                "name": name,
                "kind": "variable",
                "vType": ann,
                "rhs": rhs,
                "sig": f"(variable) {name}: {ann} = {rhs}",
                "line": line_idx,
                "file": rel_path,
            })
    return syms, details


def update_lsp_cache_for_file(rel_path: str, content: str):
    """Incrementally update cached LSP symbols for a single .tns or .py file without re-walking the workspace."""
    norm_rel = rel_path.replace("\\", "/").lstrip("/")
    if norm_rel.startswith("tensorlang/"):
        invalidate_lsp_cache()
        return
    cached = _LSP_INDEX_CACHE.get("data")
    if not cached or not (norm_rel.endswith(".tns") or norm_rel.endswith(".py")):
        return
    syms, details = _extract_file_symbol_details(norm_rel, content)
    cached.setdefault("fileSymbols", {})[norm_rel] = syms
    cached.setdefault("fileSymbolDetails", {})[norm_rel] = details
    _LSP_INDEX_CACHE["ts"] = time.time()


def _parse_doc_comment_or_docstring(comments: str, docstring: str):
    raw_text = ""
    if docstring:
        raw_text = re.sub(r'^("""|\'\'\')|("""|\'\'\')$', "", docstring.strip()).strip()
    if not raw_text and comments:
        lines_raw = [
            re.sub(r"^[ \t]*#[ \t]?", "", ln).strip()
            for ln in comments.splitlines()
        ]
        raw_text = "\n".join(ln for ln in lines_raw if not ln.startswith("=====")).strip()

    sig = ""
    desc = ""
    params = []
    returns = ""
    example = ""

    if raw_text:
        lines = raw_text.splitlines()
        section = "desc"
        desc_lines = []
        example_lines = []

        for idx, raw_ln in enumerate(lines):
            line = raw_ln.strip()
            if not line:
                continue
            if idx == 0:
                sig_desc_m = re.match(
                    r"^(?:def\s+)?([a-zA-Z_][\w.]*\s*\([^)]*\)(?:\s*->\s*[a-zA-Z_][\w.\[\], |]*?)?)\s*(?:—|--|:\s+|\s+-\s+)(.+)$",
                    line,
                )
                if sig_desc_m:
                    sig = sig_desc_m.group(1).strip()
                    desc_lines.append(sig_desc_m.group(2).strip())
                    continue
                pure_sig_m = re.match(
                    r"^(?:def\s+)?([a-zA-Z_][\w.]*\s*\([^)]*\)(?:\s*->\s*[a-zA-Z_][\w.\[\], |]*?)?)$",
                    line,
                )
                if pure_sig_m:
                    sig = pure_sig_m.group(1).strip()
                    continue
            lower = line.lower()

            # Support @param, @return, @example tags
            if lower.startswith("@param"):
                rest = re.sub(r"^@params?\s+", "", line, flags=re.IGNORECASE).strip()
                pm = re.match(r"^([a-zA-Z_]\w*(?:\s*:\s*[^:]+)?)\s*(?::|[-—])\s*(.+)$", rest)
                if pm:
                    params.append({"name": pm.group(1).strip(), "doc": pm.group(2).strip()})
                else:
                    parts = rest.split(None, 1)
                    if len(parts) == 2:
                        params.append({"name": parts[0].strip(), "doc": parts[1].strip()})
                continue
            if lower.startswith(("@return", "@returns")):
                returns = re.sub(r"^@returns?\s*:?\s*", "", line, flags=re.IGNORECASE).strip()
                continue
            if lower.startswith("@example"):
                section = "example"
                after_tag = re.sub(r"^@examples?\s*:?\s*", "", line, flags=re.IGNORECASE).strip()
                if after_tag:
                    example_lines.append(after_tag)
                continue

            if lower.startswith(("параметры:", "parameters:", "args:")):
                section = "params"
                continue
            if lower.startswith(("возвращает:", "returns:")):
                section = "returns"
                returns = line.split(":", 1)[1].strip()
                continue
            if lower.startswith(("пример:", "примеры:", "example:", "examples:")):
                section = "example"
                continue
            if lower.startswith(("описание:", "description:")):
                section = "desc"
                after_colon = line.split(":", 1)[1].strip()
                if after_colon:
                    desc_lines.append(after_colon)
                continue

            if section == "params":
                pm = re.match(r"^[-*]?\s*([a-zA-Z_]\w*(?:\s*:\s*[^:]+)?)\s*:\s*(.+)$", line)
                if pm:
                    params.append({"name": pm.group(1).strip(), "doc": pm.group(2).strip()})
                else:
                    sm = re.match(r"^[-*]?\s*([a-zA-Z_]\w*)\s*[-—]\s*(.+)$", line)
                    if sm:
                        params.append({"name": sm.group(1).strip(), "doc": sm.group(2).strip()})
            elif section == "example":
                example_lines.append(raw_ln.strip())
            elif section == "returns":
                returns = (returns + " " + line).strip() if returns else line
            else:
                desc_lines.append(line)

        desc = "\n".join(desc_lines).strip()
        example = "\n".join(example_lines).strip()

    return {
        "sig": sig,
        "desc": desc,
        "params": params,
        "returns": returns,
        "example": example,
    }


def build_dynamic_lsp_index():
    """
    Server-side implementation of tensorlang-support Dynamic Source-Code Discovery:
    Scans tensorlang/runtime/modules/*.py for @registry.register(...) and all .tns files
    for library functions & symbols, returning a fast cached JSON index for Monaco Editor.
    """
    now = time.time()
    if _LSP_INDEX_CACHE["data"] is not None and (now - _LSP_INDEX_CACHE["ts"]) < 30.0:
        return _LSP_INDEX_CACHE["data"]

    docs = {}
    builtins = [
        "type", "round", "isinstance", "super", "object", "property", "staticmethod", "abstractmethod", "ABC",
        "list", "tuple", "dict", "set", "frozenset", "filter", "map", "zip", "enumerate",
        "min", "max", "sum", "sorted", "reversed", "any", "all", "abs",
        "KeyError", "IndexError", "TypeError", "ValueError", "AttributeError", "LookupError", "ArithmeticError",
        "ZeroDivisionError", "Exception", "BaseException",
        "__name__", "__main__", "dataclass", "Decimal", "Any",
        "ROUND_HALF_UP", "ROUND_HALF_EVEN", "ROUND_HALF_DOWN", "ROUND_CEILING", "ROUND_FLOOR", "ROUND_DOWN", "ROUND_UP", "ROUND_05UP",
        "LC_ALL", "LC_NUMERIC", "LC_MONETARY"
    ]
    modules = {
        "cpu": "Низкоуровневые инструкции x86: порты ввода-вывода, регистры, битовая арифметика, задачи и прерывания",
        "mem": "Низкоуровневый доступ к физической памяти 16-бит (seg:off): read8/16, write8/16, xchg8/16, copy, fill, fill16, compare, find8, read_str, write_str, addr",
        "irq": "Модуль аппаратных и программных прерываний x86: int86, int86x, регистры ax..es/flags/cf/zf, таблица векторов IVT, @irq.handler и eoi",
        "bios": "Пакет сервисов BIOS (INT 10h, 11h, 12h, 13h, 15h, 16h, 1Ah): объединяет подмодули video, kbd, disk, system",
        "video": "Модуль видеосервисов BIOS (INT 10h): set_mode, putc, prints, println, set_cursor, clear_screen, put_pixel, get_pixel",
        "kbd": "Модуль клавиатурных сервисов BIOS (INT 16h): wait_key, get_ascii, get_scancode, key_ready, poll_ascii, flush_buffer",
        "disk": "Модуль дисковых сервисов BIOS (INT 13h): reset_disk, disk_status, read_chs, write_chs, read_lba144, write_lba144",
        "system": "Модуль системных сервисов BIOS: base_memory_kb, equipment_list, sleep_us, sleep_ms, get_rtc_ticks, apm_shutdown, warm_reboot, cold_reboot",
        "serial": "Драйвер последовательного порта UART 16550 (COM1, 0x3F8): init, read_byte, write_byte, write_str, log_line, write_hex8, write_hex16",
        "cmos": "Драйвер CMOS и часов реального времени RTC (порты 0x70/0x71): seconds, minutes, hours, day, month, year, base_mem_kb, ext_mem_kb",
        "speaker": "Драйвер системного динамика PC Speaker через таймер PIT Канал 2 (порты 0x42/0x43/0x61): tone_on, tone_off, is_enabled, beep",
        "pci": "Драйвер шины PCI Configuration Mechanism #1 (порты 0xCF8/0xCFC): vendor_id, device_id, class_id, bar0_lo/hi, device_exists",
        "pic": "Драйвер программируемого контроллера прерываний 8259A PIC (порты 0x20/0x21, 0xA0/0xA1): remap, mask_irq, unmask_irq, eoi",
        "pit": "Драйвер программируемого интервального таймера 8253/8254 PIT (порты 0x40/0x43): set_divisor, set_frequency, read_counter, reset_default",
        "sync": "Примитивы синхронизации и критических секций: enter_critical, exit_critical, spin_init, spin_lock, spin_trylock, spin_unlock, atomic_inc16/dec16",
        "alloc": "Процедурный аллокатор памяти в куче/арене (Bump Allocator): bump_init, bump_alloc, bump_reset, bump_used, bump_free_bytes",
        "vram": "Драйвер прямого доступа к видеопамяти Text Mode (0xB800) и VGA Mode 13h (0xA000): text_clear, text_putc, text_puts, text_box, gfx_clear, gfx_putpixel, gfx_rect, gfx_vsync",
        "abc": "Модуль абстрактных базовых классов (ABC, abstractmethod)",
        "decimal": "Модуль вычислений с фиксированной десятичной точностью (Decimal, ROUND_HALF_UP и др.)",
        "dataclasses": "Модуль декоратора и функций для создания data-классов (@dataclass)",
        "locale": "Модуль интернационализации, локализации и форматирования чисел и валют",
        "secrets": "Модуль криптографически стойких случайных чисел",
        "timeit": "Модуль измерения времени выполнения фрагментов кода",
        "sched": "Модуль планировщика событий"
    }
    module_functions = {}
    library_functions = {}
    file_symbols = {}
    file_symbol_details = {}

    # 1. Index tensorlang/runtime/modules/**/*.py (including cpu_pkg, mem_pkg, irq_pkg)
    mod_dir = os.path.join(ROOT_DIR, "tensorlang", "runtime", "modules")
    block_re = re.compile(
        r'((?:[ \t]*#[^\r\n]*\r?\n)*)((?:[ \t]*@registry\.register\([^)]*\)\s*(?:#[^\r\n]*)?\r?\n)+)[ \t]*def\s+([a-zA-Z_]\w*)\s*\(([^)]*)\):(?:\s*\r?\n[ \t]*("""[\s\S]*?"""|\'\'\'[\s\S]*?\'\'\'))?'
    )
    reg_re = re.compile(
        r"@registry\.register\(\s*(None|'[^']*'|\"[^\"]*\")\s*,\s*('[^']*'|\"[^\"]*\")\s*,\s*('[^']*'|\"[^\"]*\")"
    )

    if os.path.isdir(mod_dir):
        for r_dirpath, r_dirnames, r_filenames in os.walk(mod_dir):
            r_dirnames[:] = [d for d in sorted(r_dirnames) if d != "__pycache__"]
            for fname in sorted(r_filenames):
                if not fname.endswith(".py"):
                    continue
                fpath = os.path.join(r_dirpath, fname)
                try:
                    with open(fpath, "r", encoding="utf-8", errors="replace") as f:
                        content = f.read()
                except Exception:
                    continue

                for m in block_re.finditer(content):
                    pre_comments = m.group(1) or ""
                    decorators = m.group(2) or ""
                    fn_name = m.group(3)
                    fn_args = m.group(4) or ""
                    docstring = m.group(5) or ""

                    parsed_doc = _parse_doc_comment_or_docstring(pre_comments, docstring)
                    clean_args = [
                        a.strip()
                        for a in fn_args.split(",")
                        if a.strip() and a.strip() not in ("self", "ctx", "args", "is_stmt", "is_statement")
                    ]

                    for dm in reg_re.finditer(decorators):
                        mod_raw, name_raw, ret_raw = dm.group(1), dm.group(2), dm.group(3)
                        mod = None if mod_raw == "None" else mod_raw[1:-1]
                        name = name_raw[1:-1]
                        if mod == "random" and name == "random_float":
                            continue
                        raw_ret_type = ret_raw[1:-1]
                        ret_map = {"none": "None", "number": "int", "str_ptr": "str", "bool": "bool", "float": "float", "array": "list"}
                        ret_type = ret_map.get(raw_ret_type, raw_ret_type)
                        full_name = f"{mod}.{name}" if mod else name

                        if parsed_doc["sig"] and "(" in parsed_doc["sig"]:
                            sig_rest = parsed_doc["sig"][parsed_doc["sig"].index("("):]
                            sig = f"{full_name}{sig_rest}"
                        else:
                            sig = parsed_doc["sig"] or (
                                f"{mod}.{name}({', '.join(clean_args)}) -> {ret_type}"
                                if mod
                                else f"{name}({', '.join(clean_args)}) -> {ret_type}"
                            )
                        kind = f"Функция модуля {mod}" if mod else "Встроенная функция (TensorLang)"
                        desc = parsed_doc["desc"] or (
                            f"Функция {name} {'модуля ' + mod if mod else '(встроенная)'} в ядре TensorLang."
                        )
                        doc_entry = {
                            "sig": sig,
                            "kind": kind,
                            "desc": desc,
                            "params": parsed_doc["params"],
                            "returns": parsed_doc["returns"] or ret_type,
                            "example": parsed_doc["example"],
                        }
                        docs[full_name] = doc_entry
                        if not mod:
                            if name not in builtins:
                                builtins.append(name)
                            docs[name] = doc_entry
                        else:
                            module_functions.setdefault(mod, {})[name] = doc_entry
                            modules.setdefault(mod, f"Модуль {mod} ядра TensorLang")

    # 1a. Ensure all LibraryRegistry functions (including loop-registered ones like irq.caller_*) and @irq.handler are indexed
    try:
        from tensorlang.runtime.registry import LibraryRegistry
        from tensorlang.runtime.modules import register_all_modules
        live_reg = LibraryRegistry()
        register_all_modules(live_reg)
        for (mod, name), sig_obj in live_reg.functions.items():
            if name.startswith("__format_"):
                continue
            ret_type = sig_obj.return_type or "any"
            full_name = f"{mod}.{name}" if mod else name
            if full_name not in docs:
                cb_doc = (getattr(sig_obj.generator_callback, "__doc__", None) or "").strip()
                parsed_cb = _parse_doc_comment_or_docstring("", cb_doc) if cb_doc else {"sig": "", "desc": "", "params": [], "returns": "", "example": ""}
                doc_entry = {
                    "sig": parsed_cb["sig"] or f"{full_name}() -> {ret_type}",
                    "kind": f"Функция модуля {mod}" if mod else "Встроенная функция (TensorLang)",
                    "desc": sig_obj.description or parsed_cb["desc"] or cb_doc or f"Функция {name} {'модуля ' + mod if mod else '(встроенная)'} в ядре TensorLang.",
                    "params": parsed_cb["params"],
                    "returns": parsed_cb["returns"] or ret_type,
                    "example": parsed_cb["example"],
                }
                docs[full_name] = doc_entry
            else:
                doc_entry = docs[full_name]
            if not mod:
                if name not in builtins:
                    builtins.append(name)
                docs.setdefault(name, doc_entry)
            else:
                module_functions.setdefault(mod, {}).setdefault(name, doc_entry)
                modules.setdefault(mod, f"Модуль {mod} ядра TensorLang")
    except Exception:
        pass

    irq_handler_doc = {
        "sig": "@irq.handler(vec: int = ...)",
        "kind": "Декоратор обработчика прерывания ISR (модуль irq)",
        "desc": "Генерирует аппаратный пролог и эпилог обработчика прерывания (PUSHA/POPA/IRET и 12-словный кадр контекста).",
        "params": [{"name": "vec: int", "doc": "Необязательный номер вектора прерывания (0x00..0xFF) для автоустановки в IVT."}],
        "returns": "None",
        "example": "@irq.handler(0x21)\ndef on_kbd():\n    irq.eoi(1)",
    }
    docs.setdefault("irq.handler", irq_handler_doc)
    module_functions.setdefault("irq", {}).setdefault("handler", irq_handler_doc)

    # 1b. Index declarative BUILTIN_SPECS and MODULE_CONSTANTS (color, keyb, cpu, etc.)
    try:
        from tensorlang.runtime.modules.builtin_specs import BUILTIN_SPECS
        for spec in BUILTIN_SPECS:
            for sig_obj in spec.to_signatures():
                mod = sig_obj.module
                name = sig_obj.name
                if name.startswith("__format_"):
                    continue
                ret_type = sig_obj.return_type or "any"
                full_name = f"{mod}.{name}" if mod else name
                if full_name not in docs:
                    doc_entry = {
                        "sig": f"{full_name}() -> {ret_type}",
                        "kind": f"Функция модуля {mod}" if mod else "Встроенная функция (TensorLang)",
                        "desc": sig_obj.description or f"Функция {name} {'модуля ' + mod if mod else '(встроенная)'} в ядре TensorLang.",
                        "params": [],
                        "returns": ret_type,
                        "example": "",
                    }
                    docs[full_name] = doc_entry
                else:
                    doc_entry = docs[full_name]
                if not mod:
                    if name not in builtins:
                        builtins.append(name)
                    if name not in docs:
                        docs[name] = doc_entry
                else:
                    module_functions.setdefault(mod, {}).setdefault(name, doc_entry)
                    modules.setdefault(mod, f"Модуль {mod} ядра TensorLang")
    except Exception:
        pass

    try:
        from tensorlang.runtime.modules.constants import MODULE_CONSTANTS
        for mod_name, const_map in MODULE_CONSTANTS.items():
            modules.setdefault(mod_name, f"Модуль {mod_name} ядра TensorLang")
            for const_name, const_val in const_map.items():
                full_key = f"{mod_name}.{const_name}"
                const_doc = {
                    "sig": f"(constant) {full_key}: int = {const_val}",
                    "kind": f"Константа модуля {mod_name}",
                    "desc": f"Константа `{const_name}` модуля `{mod_name}` (значение: `{const_val}`).",
                    "params": [],
                    "returns": "int",
                    "example": f"{full_key}",
                }
                docs.setdefault(full_key, const_doc)
                docs.setdefault(const_name, const_doc)
                module_functions.setdefault(mod_name, {})[const_name] = const_doc
    except Exception:
        pass

    # 2. Index .tns files across the workspace for library functions and file symbols
    tns_func_re = re.compile(
        r'((?:[ \t]*#[^\r\n]*\r?\n)*)[ \t]*def\s+([a-zA-Z_]\w*)\s*\(([^)]*)\):(?:\s*\r?\n[ \t]*("""[\s\S]*?"""|\'\'\'[\s\S]*?\'\'\'))?'
    )
    builtin_set = set(builtins) | {
        "print", "len", "range", "int", "round", "str", "chr", "ord", "input", "input_num",
        "getch", "check_key", "pop_char", "cpu_idle", "ctrl_pressed", "ustr", "type", "float", "bool",
        "list", "tuple", "dict", "set", "frozenset", "filter", "map", "zip", "enumerate",
        "min", "max", "sum", "sorted", "reversed", "any", "all", "abs",
        "isinstance", "super", "object", "property", "staticmethod", "abstractmethod", "ABC",
        "KeyError", "IndexError", "TypeError", "ValueError", "AttributeError", "LookupError", "ArithmeticError",
        "ZeroDivisionError", "Exception", "BaseException",
        "__name__", "__main__", "dataclass", "Decimal", "Any",
        "ROUND_HALF_UP", "ROUND_HALF_EVEN", "ROUND_HALF_DOWN", "ROUND_CEILING", "ROUND_FLOOR", "ROUND_DOWN", "ROUND_UP", "ROUND_05UP",
        "LC_ALL", "LC_NUMERIC", "LC_MONETARY"
    }
    for dirpath, dirnames, filenames in os.walk(ROOT_DIR):
        dirnames[:] = [d for d in dirnames if d not in EXCLUDED_DIRS and d != "static"]
        for fn in sorted(filenames):
            if not (fn.endswith(".tns") or fn.endswith(".py")):
                continue
            full_p = os.path.join(dirpath, fn)
            rel_p = os.path.relpath(full_p, ROOT_DIR).replace("\\", "/")
            is_stdlib_file = rel_p.startswith("tensorlang/stdlib/")
            if (rel_p.startswith("tensorlang/") and not is_stdlib_file) or rel_p.startswith("tests/"):
                continue
            try:
                with open(full_p, "r", encoding="utf-8", errors="replace") as f:
                    content = f.read()
            except Exception:
                continue

            syms, details = _extract_file_symbol_details(rel_p, content)
            file_symbols[rel_p] = syms
            file_symbol_details[rel_p] = details
            if not fn.endswith(".tns"):
                continue

            stdlib_mod_targets = []
            if is_stdlib_file and fn != "__init__.tns":
                sub_rel = rel_p[len("tensorlang/stdlib/"):]
                no_ext = os.path.splitext(sub_rel)[0]
                parts = [p for p in no_ext.split("/") if p]
                if len(parts) == 1:
                    stdlib_mod_targets.append(parts[0])
                elif len(parts) >= 2:
                    pkg_name, leaf_name = parts[0], parts[-1]
                    stdlib_mod_targets.extend([pkg_name, leaf_name, ".".join(parts)])
                for sm in stdlib_mod_targets:
                    modules.setdefault(sm, f"Стандартный модуль {sm} (tensorlang/stdlib)")
                for d_item in details:
                    if d_item["kind"] == "variable":
                        c_name = d_item["name"]
                        for sm in stdlib_mod_targets:
                            full_c = f"{sm}.{c_name}"
                            c_doc = {
                                "sig": f"(constant) {full_c}: {d_item.get('vType', 'int')} = {d_item.get('rhs', '')}",
                                "kind": f"Константа модуля {sm}",
                                "desc": f"Константа `{c_name}` модуля `{sm}` ({rel_p}).",
                                "params": [],
                                "returns": d_item.get("vType", "int"),
                                "example": full_c,
                                "file": rel_p,
                                "line": d_item.get("line", 1),
                            }
                            docs.setdefault(full_c, c_doc)
                            module_functions.setdefault(sm, {}).setdefault(c_name, c_doc)

            for m in tns_func_re.finditer(content):
                pre_comments = m.group(1) or ""
                fn_name = m.group(2)
                fn_args = m.group(3) or ""
                docstring = m.group(4) or ""
                def_pos = m.start(2)
                line_num = content.count("\n", 0, def_pos) + 1

                parsed_doc = _parse_doc_comment_or_docstring(pre_comments, docstring)
                ret_t = "None"
                if parsed_doc["returns"]:
                    r_head = re.split(r"\s*[—\-:]\s*", parsed_doc["returns"], maxsplit=1)[0].strip()
                    ret_t = r_head if r_head in ("int", "str", "bool", "float", "None", "any") else "int"
                sig = parsed_doc["sig"] or f"{fn_name}({fn_args.strip()}) -> {ret_t}"
                doc_entry = {
                    "sig": sig,
                    "kind": f"Функция библиотеки ({fn})",
                    "desc": parsed_doc["desc"] or f"Функция {fn_name} из файла {fn}.",
                    "params": parsed_doc["params"],
                    "returns": parsed_doc["returns"],
                    "example": parsed_doc["example"],
                    "file": rel_p,
                    "line": line_num,
                }
                if is_stdlib_file and stdlib_mod_targets:
                    for sm in stdlib_mod_targets:
                        full_fn = f"{sm}.{fn_name}"
                        mod_doc = dict(doc_entry)
                        mod_doc["sig"] = f"{sm}.{sig}"
                        mod_doc["kind"] = f"Функция модуля {sm} ({fn})"
                        docs[full_fn] = mod_doc
                        module_functions.setdefault(sm, {})[fn_name] = mod_doc
                if fn == "library.tns":
                    if fn_name not in builtin_set:
                        docs[fn_name] = doc_entry
                    library_functions[fn_name] = doc_entry
                elif fn_name not in builtin_set and fn_name not in docs and parsed_doc["desc"]:
                    docs[fn_name] = doc_entry

    ext_meta = {
        "name": "tensorlang-support",
        "displayName": "TensorLang & TCSS Language Support",
        "version": "1.0.0",
    }
    pkg_path = os.path.join(EXT_SUPPORT_DIR, "package.json")
    if os.path.isfile(pkg_path):
        try:
            with open(pkg_path, "r", encoding="utf-8") as pf:
                pkg = json.load(pf)
                ext_meta = {
                    "name": pkg.get("name", "tensorlang-support"),
                    "displayName": pkg.get("displayName", "TensorLang & TCSS Language Support"),
                    "version": pkg.get("version", "1.0.0"),
                    "description": pkg.get("description", ""),
                }
        except Exception:
            pass

    result = {
        "ok": True,
        "extension": ext_meta,
        "docs": docs,
        "builtins": builtins,
        "modules": modules,
        "moduleFunctions": module_functions,
        "libraryFunctions": library_functions,
        "fileSymbols": file_symbols,
        "fileSymbolDetails": file_symbol_details,
    }
    _LSP_INDEX_CACHE["data"] = result
    _LSP_INDEX_CACHE["ts"] = now
    return result


def _load_template(filename: str) -> str:
    template_path = os.path.join(os.path.dirname(__file__), "templates", filename)
    with open(template_path, "r", encoding="utf-8") as f:
        return f.read()


HTML_PAGE = _load_template("index.html")


@app.route("/")
def index():
    rendered = inject_auth_token_html(_load_template("index.html"), get_session_token(app))
    return Response(
        rendered,
        mimetype="text/html",
        headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
    )


@app.route("/icons/<path:filename>")
def serve_icons(filename):
    return send_from_directory(ICONS_DIR, filename)


@app.route("/tensorlang-support/<path:filename>")
def serve_ext_support(filename):
    return send_from_directory(EXT_SUPPORT_DIR, filename)


@app.route("/api/lsp/index")
def api_lsp_index():
    return jsonify(build_dynamic_lsp_index())


@app.route("/static/v86/<path:filename>")
def serve_v86_static(filename):
    resp = send_from_directory(STATIC_V86_DIR, filename)
    if filename.endswith(".wasm"):
        resp.headers["Content-Type"] = "application/wasm"
    return resp


@app.route("/static/monaco/<path:filename>")
def serve_monaco_static(filename):
    return send_from_directory(STATIC_MONACO_DIR, filename)


@app.route("/static/js/<path:filename>")
def serve_web_ide_js(filename):
    resp = send_from_directory(STATIC_JS_DIR, filename)
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return resp


@app.route("/os-image.img")
def serve_os_image():
    resp = send_from_directory(ROOT_DIR, "os-image.img")
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return resp


@app.route("/api/files")
def api_files():
    files, folders = get_project_files()
    return jsonify({"ok": True, "files": files, "folders": folders})


def _handle_save_file_payload(data: dict):
    rel_raw = data.get("path", "")
    norm_full, clean_rel, status_code = resolve_jailed_path(ROOT_DIR, rel_raw)
    if norm_full is None:
        return jsonify({"ok": False, "error": clean_rel}), status_code

    content = data.get("content", "")
    if not isinstance(content, str):
        return jsonify({"ok": False, "error": "Invalid content type"}), 400
    auto_update = bool(data.get("auto_update", True))
    fallback_prog = str(data.get("fallback_program") or "test").strip() or "test"

    os.makedirs(os.path.dirname(norm_full), exist_ok=True)
    with open(norm_full, "w", encoding="utf-8") as f:
        f.write(content)

    if norm_full.endswith(".tns") or norm_full.endswith(".py"):
        update_lsp_cache_for_file(clean_rel, content)

    if not auto_update:
        return jsonify({"ok": True, "path": clean_rel, "build_performed": False})

    kind, target = infer_program_target(clean_rel, fallback_program=fallback_prog)
    run_cmd = None
    target_label = None

    if kind == "program":
        run_cmd = target
        target_label = f"{target.upper()}.BIN"
    elif kind in ("sysui", "sysnet"):
        run_cmd = target
        target_label = f"{target.upper()}.BIN"
    elif kind == "api":
        target_label = f"API:{target.upper()} dependents"
    elif kind == "settings_cfg":
        target_label = "SETTINGS.CFG"
    elif kind == "kernel":
        target_label = "KERNEL.BIN"
    elif kind == "all":
        target_label = "ALL PROGRAMS"
    elif clean_rel.startswith("tensorlang/") and fallback_prog:
        kind = "program"
        target = fallback_prog
        run_cmd = fallback_prog
        target_label = f"{fallback_prog.upper()}.BIN"

    if kind and target:
        build_ok, output, elapsed_ms = run_disk_update_for_target(
            kind, target, fallback_program=fallback_prog
        )
        return jsonify(
            {
                "ok": True,
                "path": clean_rel,
                "build_performed": True,
                "build_ok": build_ok,
                "program": target,
                "target_label": target_label,
                "run_cmd": run_cmd,
                "output": output,
                "elapsed_ms": elapsed_ms,
            }
        )

    return jsonify({"ok": True, "path": clean_rel, "build_performed": False})


@app.route("/api/save", methods=["POST"])
@require_auth
def api_save():
    data = request.get_json(silent=True) or {}
    return _handle_save_file_payload(data)


@app.route("/api/file", methods=["GET", "POST", "PUT", "DELETE"])
def api_file():
    if request.method == "GET":
        if request.headers.get(AUTH_HEADER):
            auth_err = check_request_auth(request, app)
            if auth_err is not None:
                return jsonify(auth_err[0]), auth_err[1]
        rel_path = request.args.get("path", "")
        norm_full, clean_rel, status_code = resolve_jailed_path(ROOT_DIR, rel_path)
        if norm_full is None:
            return jsonify({"ok": False, "error": clean_rel}), status_code
        if not os.path.isfile(norm_full):
            return jsonify({"ok": False, "error": "File not found"}), 404
        if norm_full.endswith(BINARY_EXTENSIONS):
            return jsonify(
                {
                    "ok": True,
                    "path": clean_rel,
                    "is_binary": True,
                    "content": format_binary_preview(norm_full, clean_rel),
                }
            )
        with open(norm_full, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()
        return jsonify({"ok": True, "path": clean_rel, "is_binary": False, "content": content})

    # Mutating methods (POST, PUT, DELETE) strictly require session token + Origin check
    auth_failure = check_request_auth(request, app)
    if auth_failure is not None:
        return jsonify(auth_failure[0]), auth_failure[1]

    data = request.get_json(silent=True) or {}
    if request.method == "DELETE":
        import shutil

        rel_path = data.get("path") or request.args.get("path", "")
        norm_full, clean_rel, status_code = resolve_jailed_path(ROOT_DIR, rel_path)
        if norm_full is None:
            return jsonify({"ok": False, "error": clean_rel}), status_code
        if not os.path.exists(norm_full):
            return jsonify({"ok": False, "error": "File or folder not found"}), 404
        if os.path.isdir(norm_full):
            shutil.rmtree(norm_full)
        else:
            os.remove(norm_full)
        _LSP_INDEX_CACHE["data"] = None
        return jsonify({"ok": True, "path": clean_rel})

    return _handle_save_file_payload(data)


@app.route("/api/folder", methods=["POST"])
@require_auth
def api_folder():
    data = request.get_json(silent=True) or {}
    rel_path = data.get("path") or ""
    norm_full, clean_rel, status_code = resolve_jailed_path(ROOT_DIR, rel_path)
    if norm_full is None:
        return jsonify({"ok": False, "error": clean_rel}), status_code
    try:
        os.makedirs(norm_full, exist_ok=True)
        return jsonify({"ok": True, "path": clean_rel})
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


@app.route("/api/file/rename", methods=["POST"])
@require_auth
def api_file_rename():
    data = request.get_json(silent=True) or {}
    old_rel = data.get("old_path") or ""
    new_name = (data.get("new_name") or "").strip()
    if not old_rel or not new_name:
        return jsonify({"ok": False, "error": "Missing path or name"}), 400
    old_full, clean_old_rel, status_old = resolve_jailed_path(ROOT_DIR, old_rel)
    if old_full is None:
        return jsonify({"ok": False, "error": clean_old_rel}), status_old
    if not os.path.exists(old_full):
        return jsonify({"ok": False, "error": "File or folder not found"}), 404

    parent_rel = os.path.dirname(clean_old_rel).replace("\\", "/")
    target_rel = f"{parent_rel}/{new_name}" if parent_rel else new_name
    new_full, clean_new_rel, status_new = resolve_jailed_path(ROOT_DIR, target_rel)
    if new_full is None:
        return jsonify({"ok": False, "error": clean_new_rel}), status_new
    try:
        os.makedirs(os.path.dirname(new_full), exist_ok=True)
        os.rename(old_full, new_full)
        _LSP_INDEX_CACHE["data"] = None
        return jsonify({"ok": True, "old_path": clean_old_rel, "new_path": clean_new_rel})
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


@app.route("/api/file/delete", methods=["POST"])
@require_auth
def api_file_delete():
    import shutil

    data = request.get_json(silent=True) or {}
    rel_path = data.get("path") or ""
    norm_full, clean_rel, status_code = resolve_jailed_path(ROOT_DIR, rel_path)
    if norm_full is None:
        return jsonify({"ok": False, "error": clean_rel}), status_code
    if not os.path.exists(norm_full):
        return jsonify({"ok": False, "error": "File or folder not found"}), 404
    try:
        if os.path.isdir(norm_full):
            shutil.rmtree(norm_full)
        else:
            os.remove(norm_full)
        _LSP_INDEX_CACHE["data"] = None
        return jsonify({"ok": True, "path": clean_rel})
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


@app.route("/api/build", methods=["POST"])
@app.route("/api/qemu/build", methods=["POST"])
@require_auth
def api_build():
    data = request.get_json(silent=True) or {}
    rel_path = (data.get("path") or "").strip()
    prog = (data.get("program") or "test").strip()
    if rel_path:
        norm_full, clean_rel, status_code = resolve_jailed_path(ROOT_DIR, rel_path)
        if norm_full is None:
            return jsonify({"ok": False, "error": clean_rel}), status_code
        kind, target = infer_program_target(clean_rel, fallback_program=prog or "test")
        if not kind or not target:
            return jsonify({"ok": False, "error": f"No build target inferred for {clean_rel}"}), 400
    else:
        if not re.match(r"^[A-Za-z0-9_-]{1,32}$", prog):
            return jsonify({"ok": False, "error": "Invalid program name"}), 400
        if prog == "all":
            kind, target = "all", "all"
        elif prog == "kernel":
            kind, target = "kernel", "kernel"
        else:
            kind, target = "program", prog
    ok, output, elapsed_ms = run_disk_update_for_target(kind, target, fallback_program=prog or "test")
    return jsonify({"ok": ok, "kind": kind, "target": target, "output": output, "elapsed_ms": elapsed_ms})


@app.route("/api/compile", methods=["POST"])
@require_auth
def api_compile():
    """Compile a workspace ``.tns`` file or inline ``code`` snippet under ``BUILD_LOCK``."""
    data = request.get_json(silent=True) or {}
    rel_path = data.get("path")
    inline_code = data.get("code")
    is_kernel = bool(data.get("is_kernel", False))

    with BUILD_LOCK:
        _ensure_fresh_compiler_modules()
        from tensorlang.compiler import TensorLangCompiler

        t0 = time.time()
        tmp_src_path = None
        try:
            if rel_path:
                src_path, clean_rel, status_code = resolve_jailed_path(ROOT_DIR, str(rel_path))
                if src_path is None:
                    return jsonify({"ok": False, "error": clean_rel}), status_code
                if not os.path.isfile(src_path):
                    return jsonify({"ok": False, "error": "Source file not found"}), 404
            elif isinstance(inline_code, str) and inline_code.strip():
                scratch_dir = os.path.join(ROOT_DIR, "build", "tmp")
                os.makedirs(scratch_dir, exist_ok=True)
                fd_s, tmp_src_path = tempfile.mkstemp(prefix="inline_", suffix=".tns", dir=scratch_dir)
                os.close(fd_s)
                with open(tmp_src_path, "w", encoding="utf-8") as sfh:
                    sfh.write(inline_code)
                src_path = tmp_src_path
                clean_rel = "<inline>.tns"
            else:
                return jsonify({"ok": False, "error": "Provide 'path' or 'code'"}), 400

            out_dir = os.path.join(ROOT_DIR, "build", "tmp")
            os.makedirs(out_dir, exist_ok=True)
            fd_a, tmp_asm = tempfile.mkstemp(prefix="cmp_", suffix=".asm", dir=out_dir)
            os.close(fd_a)
            try:
                compiler = TensorLangCompiler(opt_level=int(data.get("opt_level", 1)))
                compiler.compile(
                    src_path,
                    output_asm=tmp_asm,
                    output_bin=None,
                    debug=False,
                    is_kernel=is_kernel,
                    use_spinner=False,
                )
                with open(tmp_asm, "r", encoding="utf-8", errors="replace") as afh:
                    asm_text = afh.read()
            finally:
                if os.path.exists(tmp_asm):
                    try:
                        os.remove(tmp_asm)
                    except OSError:
                        pass

            elapsed_ms = int((time.time() - t0) * 1000)
            return jsonify(
                {
                    "ok": True,
                    "path": clean_rel,
                    "asm": asm_text,
                    "elapsed_ms": elapsed_ms,
                }
            )
        except Exception as exc:
            elapsed_ms = int((time.time() - t0) * 1000)
            tb_text = getattr(exc, "python_traceback", None) or str(exc)
            return jsonify({"ok": False, "error": tb_text, "elapsed_ms": elapsed_ms}), 400
        finally:
            if tmp_src_path and os.path.exists(tmp_src_path):
                try:
                    os.remove(tmp_src_path)
                except OSError:
                    pass


@app.route("/api/debug-map/<path:app_name>", methods=["GET"])
def api_debug_map(app_name: str):
    if ".." in app_name or "/" in app_name or "\\" in app_name or "\x00" in app_name:
        return jsonify({"ok": False, "error": "Path traversal forbidden"}), 403
    try:
        debug_map = build_source_debug_map(app_name, compile_if_missing=True)
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
    if debug_map is None:
        return jsonify({"ok": False, "error": f"Application {app_name!r} not found"}), 404
    return jsonify(debug_map)


@app.route("/api/floppy/sync", methods=["POST"])
@require_auth
def api_floppy_sync():
    """Differential FAT12 floppy sync extracting guest user files and applying overlay onto ``os-image.img``."""
    target_img_path = app.config.get("TL_OS_IMAGE_PATH") or OS_IMAGE
    guest_bytes = None
    files_map = None
    inject_bins = None
    persist_cache = True

    content_type = (request.content_type or "").lower()
    try:
        if "application/octet-stream" in content_type:
            raw_body = request.get_data(cache=False)
            if not raw_body:
                return jsonify({"ok": False, "error": "Empty binary floppy payload"}), 400
            guest_bytes = raw_body
        elif "multipart/form-data" in content_type and "image" in request.files:
            guest_bytes = request.files["image"].read()
        else:
            data = request.get_json(silent=True) or {}
            b64_img = data.get("image_base64")
            if isinstance(b64_img, str) and b64_img.strip():
                guest_bytes = base64.b64decode(b64_img)
            raw_files = data.get("files")
            if isinstance(raw_files, dict):
                files_map = decode_files_map_payload(raw_files)
            raw_bins = data.get("inject_binaries")
            if isinstance(raw_bins, dict):
                inject_bins = decode_files_map_payload(raw_bins)
            if "persist_cache" in data:
                persist_cache = bool(data["persist_cache"])

        if guest_bytes is None and files_map is None and inject_bins is None:
            return jsonify({"ok": False, "error": "Provide 'image_base64', binary body, or 'files' map"}), 400

        with BUILD_LOCK:
            report = sync_floppy_differential(
                target_img_path,
                guest_image_bytes=guest_bytes,
                files_map=files_map,
                inject_binaries=inject_bins,
                persist_cache=persist_cache,
            )
        return jsonify(report)
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


def _resolve_python_script_path(script_arg: str, cur_dir: str, active_tab: str, open_py_tabs: list):
    """Resolve a .py filename like 'test.py' to its workspace path if not directly in cur_dir."""
    cand_direct = os.path.abspath(os.path.join(cur_dir, script_arg))
    if os.path.isfile(cand_direct):
        return cand_direct
    cand_root = os.path.abspath(os.path.join(ROOT_DIR, script_arg))
    if os.path.isfile(cand_root):
        return cand_root
    base = os.path.basename(script_arg)
    if active_tab and active_tab.endswith(".py") and os.path.basename(active_tab) == base:
        full_act = os.path.abspath(os.path.join(ROOT_DIR, active_tab))
        if os.path.isfile(full_act):
            return full_act
    for p in open_py_tabs or []:
        if os.path.basename(p) == base:
            full_p = os.path.abspath(os.path.join(ROOT_DIR, p))
            if os.path.isfile(full_p):
                return full_p
    for dirpath, dirnames, filenames in os.walk(ROOT_DIR):
        dirnames[:] = [d for d in dirnames if d not in EXCLUDED_DIRS]
        if base in filenames:
            return os.path.join(dirpath, base)
    return cand_direct


_TL_INPUT_MARKER = "\x00__TL_INPUT_REQ__"
_ACTIVE_PY_SESSION = {
    "proc": None,
    "queue": None,
    "output_acc": "",
    "cwd": "",
    "repl_mode": False,
    "prefix_msg": "",
    "suffix_msg": "",
    "empty_msg": "",
    "killed_by_ctrl_c": False,
}
_ACTIVE_TERM_PROC = {
    "proc": None,
    "killed_by_ctrl_c": False,
}


def _kill_active_py_session(by_ctrl_c: bool = False):
    if by_ctrl_c:
        _ACTIVE_PY_SESSION["killed_by_ctrl_c"] = True
    proc = _ACTIVE_PY_SESSION.get("proc")
    if proc is not None:
        try:
            proc.kill()
            proc.wait(timeout=2)
        except Exception:
            pass
    _ACTIVE_PY_SESSION["proc"] = None
    _ACTIVE_PY_SESSION["queue"] = None

    tproc = _ACTIVE_TERM_PROC.get("proc")
    if tproc is not None and by_ctrl_c:
        _ACTIVE_TERM_PROC["killed_by_ctrl_c"] = True
        try:
            tproc.kill()
        except Exception:
            pass


def _advance_py_session():
    import queue as _q_mod

    proc = _ACTIVE_PY_SESSION.get("proc")
    q = _ACTIVE_PY_SESSION.get("queue")
    rel_cwd = _ACTIVE_PY_SESSION.get("cwd", "")
    repl_mode = bool(_ACTIVE_PY_SESSION.get("repl_mode", False))

    if proc is None or q is None:
        return jsonify({"ok": False, "running": False, "waiting_input": False, "output": "No active interactive process.", "cwd": rel_cwd, "repl_mode": repl_mode})

    first_wait = True
    while True:
        try:
            kind, payload = q.get(timeout=0.25 if first_wait else 0.02)
            first_wait = False
        except _q_mod.Empty:
            if _ACTIVE_PY_SESSION.get("killed_by_ctrl_c"):
                kind, payload = "eof", ""
            else:
                clean_partial = re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "", _ACTIVE_PY_SESSION.get("output_acc", "")).strip("\n")
                prefix = _ACTIVE_PY_SESSION.get("prefix_msg", "")
                display_out = (prefix + ("\n" + clean_partial if clean_partial else "")).strip("\n") if prefix else clean_partial
                return jsonify(
                    {
                        "ok": True,
                        "running": True,
                        "waiting_input": False,
                        "output": display_out,
                        "cwd": rel_cwd,
                        "repl_mode": repl_mode,
                    }
                )

        if kind == "line":
            if _TL_INPUT_MARKER in payload:
                before, _ = payload.split(_TL_INPUT_MARKER, 1)
                _ACTIVE_PY_SESSION["output_acc"] += before
                clean_partial = re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "", _ACTIVE_PY_SESSION["output_acc"])
                prefix = _ACTIVE_PY_SESSION.get("prefix_msg", "")
                display_out = (prefix + "\n" + clean_partial).strip("\n") if prefix else clean_partial.strip("\n")
                prompt_label = before.strip() or "input(): "
                return jsonify(
                    {
                        "ok": True,
                        "running": False,
                        "waiting_input": True,
                        "input_prompt": prompt_label,
                        "output": display_out,
                        "cwd": rel_cwd,
                        "repl_mode": repl_mode,
                    }
                )
            else:
                _ACTIVE_PY_SESSION["output_acc"] += payload
        else:
            # Process finished ('eof' or 'err')
            was_ctrl_c = bool(_ACTIVE_PY_SESSION.get("killed_by_ctrl_c"))
            try:
                if proc is not None:
                    proc.wait(timeout=5)
            except Exception:
                pass
            rc = proc.returncode if (proc is not None and proc.returncode is not None) else 1
            _kill_active_py_session()

            clean_out = re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "", _ACTIVE_PY_SESSION.get("output_acc", "")).strip()
            parts = []
            if _ACTIVE_PY_SESSION.get("prefix_msg"):
                parts.append(_ACTIVE_PY_SESSION["prefix_msg"])
            if clean_out:
                parts.append(clean_out)
            if was_ctrl_c:
                parts.append("^C\nKeyboardInterrupt")
            else:
                if not clean_out and _ACTIVE_PY_SESSION.get("empty_msg"):
                    parts.append(_ACTIVE_PY_SESSION["empty_msg"])
                if _ACTIVE_PY_SESSION.get("suffix_msg"):
                    parts.append(_ACTIVE_PY_SESSION["suffix_msg"])

            return jsonify(
                {
                    "ok": (rc == 0) and not was_ctrl_c,
                    "running": False,
                    "waiting_input": False,
                    "output": "\n".join(parts),
                    "cwd": rel_cwd,
                    "repl_mode": repl_mode,
                }
            )


def _start_interactive_py_script(
    script_path: str,
    extra_args: list,
    work_dir: str,
    rel_cwd: str,
    repl_mode: bool = False,
    prefix_msg: str = "",
    suffix_msg: str = "",
    empty_msg: str = "",
):
    import queue as _q_mod
    import threading

    _kill_active_py_session()

    runner_code = (
        "import builtins, sys, os, runpy, time as _t_mod, calendar as _cal_mod\n"
        "_orig_localtime = _t_mod.localtime\n"
        "_orig_gmtime = _t_mod.gmtime\n"
        "class _TLStructTime(tuple):\n"
        "    def __new__(cls, st, is_gmt=False):\n"
        "        obj = super().__new__(cls, tuple(st))\n"
        "        obj._st = st\n"
        "        obj._is_gmt = is_gmt\n"
        "        return obj\n"
        "    def __getattr__(self, name):\n"
        "        return getattr(self._st, name)\n"
        "    def __repr__(self):\n"
        "        return repr(self._st)\n"
        "    def __str__(self):\n"
        "        return str(self._st)\n"
        "    def _shift(self, delta):\n"
        "        base = _cal_mod.timegm(self._st) if self._is_gmt else _t_mod.mktime(self._st)\n"
        "        new_st = _orig_gmtime(base + float(delta)) if self._is_gmt else _orig_localtime(base + float(delta))\n"
        "        return _TLStructTime(new_st, self._is_gmt)\n"
        "    def __add__(self, other):\n"
        "        if isinstance(other, (int, float)):\n"
        "            return self._shift(other)\n"
        "        return super().__add__(other)\n"
        "    def __radd__(self, other):\n"
        "        if isinstance(other, (int, float)):\n"
        "            return self._shift(other)\n"
        "        return NotImplemented\n"
        "    def __sub__(self, other):\n"
        "        if isinstance(other, (int, float)):\n"
        "            return self._shift(-other)\n"
        "        return NotImplemented\n"
        "_t_mod.localtime = lambda *a: _TLStructTime(_orig_localtime(*a), False)\n"
        "_t_mod.gmtime = lambda *a: _TLStructTime(_orig_gmtime(*a), True)\n"
        "def _tl_input(prompt=''):\n"
        "    p = str(prompt) if prompt is not None else ''\n"
        "    sys.stdout.write(p + '\\x00__TL_INPUT_REQ__\\n')\n"
        "    sys.stdout.flush()\n"
        "    line = sys.stdin.readline()\n"
        "    if not line:\n"
        "        raise EOFError('EOF when reading a line')\n"
        "    return line.rstrip('\\r\\n')\n"
        "builtins.input = _tl_input\n"
        "target = sys.argv[1]\n"
        "sys.argv = sys.argv[1:]\n"
        "sys.path.insert(0, os.path.dirname(os.path.abspath(target)))\n"
        "runpy.run_path(target, run_name='__main__')\n"
    )

    try:
        proc = subprocess.Popen(
            [sys.executable, "-u", "-c", runner_code, script_path, *extra_args],
            cwd=work_dir,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"},
        )
    except Exception as e:
        return jsonify({"ok": False, "waiting_input": False, "output": str(e), "cwd": rel_cwd, "repl_mode": repl_mode})

    q = _q_mod.Queue()

    def _reader(pipe, out_q):
        try:
            for line in iter(pipe.readline, ""):
                out_q.put(("line", line))
        except Exception as exc:
            out_q.put(("err", str(exc)))
        finally:
            out_q.put(("eof", ""))

    t = threading.Thread(target=_reader, args=(proc.stdout, q), daemon=True)
    t.start()

    _ACTIVE_PY_SESSION["proc"] = proc
    _ACTIVE_PY_SESSION["queue"] = q
    _ACTIVE_PY_SESSION["output_acc"] = ""
    _ACTIVE_PY_SESSION["cwd"] = rel_cwd
    _ACTIVE_PY_SESSION["repl_mode"] = repl_mode
    _ACTIVE_PY_SESSION["prefix_msg"] = prefix_msg
    _ACTIVE_PY_SESSION["suffix_msg"] = suffix_msg
    _ACTIVE_PY_SESSION["empty_msg"] = empty_msg
    _ACTIVE_PY_SESSION["killed_by_ctrl_c"] = False

    return _advance_py_session()


@app.route("/api/repl", methods=["POST"])
@require_auth
def api_repl():
    """Execute a Python snippet inside the subprocess-isolated REPL sandbox."""
    data = request.get_json(silent=True) or {}
    code_str = data.get("code")
    if code_str is None:
        code_str = data.get("command", "")
    if not isinstance(code_str, str):
        return jsonify({"ok": False, "error": "Invalid REPL code parameter"}), 400

    rel_cwd = (data.get("cwd") or "").strip()
    cur_dir, clean_cwd, cwd_status = resolve_jailed_path(ROOT_DIR, rel_cwd, allow_root=True)
    if cur_dir is None:
        return jsonify({"ok": False, "error": clean_cwd}), cwd_status
    if not os.path.isdir(cur_dir):
        cur_dir = ROOT_DIR
        clean_cwd = ""

    raw_timeout = data.get("timeout", DEFAULT_REPL_TIMEOUT)
    try:
        timeout_val = float(raw_timeout)
    except (TypeError, ValueError):
        timeout_val = DEFAULT_REPL_TIMEOUT

    reset = bool(data.get("reset", False))
    result = execute_repl_snippet(code_str, timeout=timeout_val, cwd=cur_dir, reset=reset)
    result["cwd"] = clean_cwd
    result["repl_mode"] = not bool(result.get("exited", False))
    return jsonify(result)


@app.route("/api/terminal", methods=["POST"])
@require_auth
def api_terminal():
    """Execute shell commands or subprocess-isolated Python REPL from the integrated terminal."""
    data = request.get_json(silent=True) or {}
    cmd = (data.get("command") or "").strip()
    raw_cwd = (data.get("cwd") or "").strip()
    repl_mode = bool(data.get("repl_mode", False))
    active_tab = (data.get("active_tab") or "").strip().replace("\\", "/").lstrip("/")
    open_py_tabs = data.get("open_py_tabs") or []

    cur_dir, rel_cwd, cwd_status = resolve_jailed_path(ROOT_DIR, raw_cwd, allow_root=True)
    if cur_dir is None:
        return jsonify({"ok": False, "error": rel_cwd}), cwd_status
    if not os.path.isdir(cur_dir):
        cur_dir = ROOT_DIR
        rel_cwd = ""

    # 0. Handle interactive stdin input, live output polling, or Ctrl+C termination for a running/paused script or command
    if data.get("poll_running"):
        return _advance_py_session()

    if "stdin_input" in data or data.get("cancel_stdin"):
        if data.get("cancel_stdin"):
            sess_repl = bool(_ACTIVE_PY_SESSION.get("repl_mode", repl_mode))
            _kill_active_py_session(by_ctrl_c=True)
            parts = []
            if _ACTIVE_PY_SESSION.get("prefix_msg"):
                parts.append(_ACTIVE_PY_SESSION["prefix_msg"])
            clean_acc = re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "", _ACTIVE_PY_SESSION.get("output_acc", "")).strip()
            if clean_acc:
                parts.append(clean_acc)
            parts.append("^C\nKeyboardInterrupt")
            return jsonify({"ok": False, "waiting_input": False, "output": "\n".join(parts), "cwd": rel_cwd, "repl_mode": sess_repl})

        proc = _ACTIVE_PY_SESSION.get("proc")
        if proc is None or proc.poll() is not None:
            _kill_active_py_session()
            return jsonify({"ok": False, "waiting_input": False, "output": "Процесс уже завершён.", "cwd": rel_cwd, "repl_mode": repl_mode})

        user_line = str(data.get("stdin_input") or "")
        _ACTIVE_PY_SESSION["output_acc"] += user_line + "\n"
        try:
            proc.stdin.write(user_line + "\n")
            proc.stdin.flush()
        except Exception as e:
            _kill_active_py_session()
            return jsonify({"ok": False, "waiting_input": False, "output": f"Ошибка передачи stdin: {e}", "cwd": rel_cwd, "repl_mode": repl_mode})
        return _advance_py_session()

    # Starting a new command cancels any stale interactive session
    _kill_active_py_session()

    if not cmd:
        return jsonify({"ok": True, "output": "", "cwd": rel_cwd, "repl_mode": repl_mode})

    # 1. Check if user typed bare 'python' / 'python3' / 'py' (either in shell or inside REPL)
    if cmd in {"python", "python3", "py"}:
        target_py_rel = None
        if active_tab and active_tab.endswith(".py"):
            target_py_rel = active_tab
        elif open_py_tabs:
            target_py_rel = open_py_tabs[0]
        elif os.path.isfile(os.path.join(ROOT_DIR, "lama_os/programs/test/test.py")):
            target_py_rel = "lama_os/programs/test/test.py"

        py_ver = sys.version.split()[0]
        repl_banner = f"Python {py_ver} Interactive REPL активен (вводите Python-код прямо в терминал, или 'exit' для выхода)."

        if target_py_rel:
            full_py, _, py_st = resolve_jailed_path(ROOT_DIR, target_py_rel)
            if py_st == 200 and full_py and os.path.isfile(full_py):
                return _start_interactive_py_script(
                    script_path=full_py,
                    extra_args=[],
                    work_dir=ROOT_DIR,
                    rel_cwd=rel_cwd,
                    repl_mode=True,
                    prefix_msg=f"[Запуск {target_py_rel}]",
                    suffix_msg=repl_banner,
                    empty_msg="(Скрипт выполнен без вывода)",
                )

        return jsonify(
            {
                "ok": True,
                "output": repl_banner,
                "cwd": rel_cwd,
                "repl_mode": True,
            }
        )

    # 2. If currently in Python REPL mode (>>>), evaluate inside subprocess-isolated REPL sandbox
    if repl_mode:
        if cmd in {"exit", "exit()", "quit", "quit()"}:
            return jsonify(
                {
                    "ok": True,
                    "output": "Выход из интерактивного режима Python.",
                    "cwd": rel_cwd,
                    "repl_mode": False,
                }
            )
        if not re.match(r"^(?:python3?|py)\s+", cmd):
            repl_res = execute_repl_snippet(cmd, timeout=DEFAULT_REPL_TIMEOUT, cwd=cur_dir)
            if repl_res.get("exited"):
                exit_code = repl_res.get("exit_code", 0)
                out_msg = repl_res.get("output") or f"Выход из интерактивного режима Python (код {exit_code})."
                return jsonify(
                    {
                        "ok": bool(repl_res.get("ok", True)),
                        "exited": True,
                        "exit_code": exit_code,
                        "output": out_msg,
                        "cwd": rel_cwd,
                        "repl_mode": False,
                    }
                )
            return jsonify(
                {
                    "ok": bool(repl_res.get("ok", False)),
                    "timed_out": bool(repl_res.get("timed_out", False)),
                    "output": repl_res.get("output", ""),
                    "cwd": rel_cwd,
                    "repl_mode": True,
                }
            )

    # 3. Handle 'python <script>.py [args...]' smart path resolution
    m_py_script = re.match(r'^(?:python3?|py)\s+([^\s"-][^\s]*\.py|"[^"]+\.py"|\'[^\']+\.py\')(.*)$', cmd)
    if m_py_script:
        raw_script = m_py_script.group(1).strip('"').strip("'")
        rest_args = m_py_script.group(2) or ""
        resolved_script = _resolve_python_script_path(raw_script, cur_dir, active_tab, open_py_tabs)
        real_root = os.path.realpath(ROOT_DIR)
        try:
            if os.path.commonpath([real_root, os.path.realpath(resolved_script)]) != real_root:
                return jsonify({"ok": False, "output": "Access outside workspace denied", "cwd": rel_cwd, "repl_mode": False}), 403
        except ValueError:
            return jsonify({"ok": False, "output": "Access outside workspace denied", "cwd": rel_cwd, "repl_mode": False}), 403
        import shlex

        try:
            extra_list = [a.strip('"').strip("'") for a in shlex.split(rest_args.strip(), posix=(os.name != "nt"))] if rest_args.strip() else []
        except Exception:
            extra_list = rest_args.strip().split() if rest_args.strip() else []
        return _start_interactive_py_script(
            script_path=resolved_script,
            extra_args=extra_list,
            work_dir=cur_dir,
            rel_cwd=rel_cwd,
            repl_mode=False,
        )

    # 4. Handle 'cd' command to change persistent terminal directory
    m_cd = re.match(r"^cd(?:\s+(.+))?$", cmd)
    if m_cd:
        target_arg = (m_cd.group(1) or "").strip().strip('"').strip("'").replace("\\", "/")
        if not target_arg or target_arg == "~":
            new_dir = ROOT_DIR
        else:
            new_dir = os.path.abspath(os.path.join(cur_dir, target_arg))
        real_root = os.path.realpath(ROOT_DIR)
        try:
            if os.path.commonpath([real_root, os.path.realpath(new_dir)]) != real_root:
                return jsonify({"ok": False, "output": "cd: Access outside workspace denied", "cwd": rel_cwd, "repl_mode": False})
        except ValueError:
            return jsonify({"ok": False, "output": "cd: Access outside workspace denied", "cwd": rel_cwd, "repl_mode": False})
        if not os.path.isdir(new_dir):
            return jsonify({"ok": False, "output": f"cd: no such directory: {target_arg}", "cwd": rel_cwd, "repl_mode": False})
        new_rel = "" if os.path.realpath(new_dir) == real_root else os.path.relpath(new_dir, ROOT_DIR).replace("\\", "/")
        return jsonify({"ok": True, "output": "", "cwd": new_rel, "repl_mode": False})

    ensure_build_tools()

    # 5. Intercept 'make run-ex*' / 'make run-example' / 'make run' / 'qemu-system-*'
    m_run_ex = re.match(r"^make\s+(?:run-ex([1-4])|run-example\s+EX=([a-zA-Z0-9_]+))\s*$", cmd)
    if m_run_ex:
        ex_map = {
            "1": "01_bios_hw_os",
            "2": "02_custom_fs_os",
            "3": "03_multitasking_syscall_os",
            "4": "04_direct_vga_os",
        }
        ex_dir = ex_map.get(m_run_ex.group(1)) if m_run_ex.group(1) else m_run_ex.group(2)
        ok, msg, _ = run_disk_update_for_target("example_os", ex_dir)
        if ok:
            full_msg = f"{msg}\nЗапущена эталонная ОС examples_os/{ex_dir}/kernel.tns в окне QEMU Preview справа."
            return jsonify({"ok": True, "output": full_msg, "cwd": rel_cwd, "action": "reboot_qemu", "repl_mode": False})
        return jsonify({"ok": False, "output": msg, "cwd": rel_cwd, "repl_mode": False})

    if re.match(r"^make\s+run(\s+.*)?$", cmd):
        extra_args = cmd[len("make run") :].strip()
        build_cmd = f"make all {extra_args}".strip()
        try:
            with BUILD_LOCK:
                res = subprocess.run(
                    ["powershell", "-NoProfile", "-Command", build_cmd] if os.name == "nt" else ["bash", "-c", build_cmd],
                    cwd=cur_dir,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=120,
                )
                if res.returncode == 0:
                    try:
                        reapply_cached_overlay_to_image(OS_IMAGE)
                    except Exception:
                        pass
            raw_out = (res.stdout or "") + ("\n" + res.stderr if res.stderr else "")
            clean_out = re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "", raw_out).strip()
            if res.returncode == 0:
                msg = (
                    (clean_out + "\n") if clean_out else ""
                ) + "qemu-system-x86_64 -drive file=os-image.img,format=raw,if=floppy -> Запущено в окне QEMU Preview справа."
                return jsonify({"ok": True, "output": msg, "cwd": rel_cwd, "action": "reboot_qemu", "repl_mode": False})
            return jsonify({"ok": False, "output": clean_out, "cwd": rel_cwd, "repl_mode": False})
        except Exception as e:
            return jsonify({"ok": False, "output": str(e), "cwd": rel_cwd, "repl_mode": False})

    if re.match(r"^qemu-system-(x86_64|i386)\b", cmd):
        return jsonify(
            {
                "ok": True,
                "output": "Эмулятор QEMU перезапущен с актуальным образом os-image.img в панели Preview справа.",
                "cwd": rel_cwd,
                "action": "reboot_qemu",
                "repl_mode": False,
            }
        )

    # Provide python -> python3 alias and close stdin (DEVNULL) so interactive commands never hang
    wrapped_cmd = f"shopt -s expand_aliases\nalias python=python3\n{cmd}"
    try:
        _ACTIVE_TERM_PROC["killed_by_ctrl_c"] = False
        tproc = subprocess.Popen(
            ["powershell", "-NoProfile", "-Command", cmd] if os.name == "nt" else ["bash", "-c", wrapped_cmd],
            cwd=cur_dir,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        _ACTIVE_TERM_PROC["proc"] = tproc
        try:
            stdout_str, stderr_str = tproc.communicate(timeout=60)
        except subprocess.TimeoutExpired:
            tproc.kill()
            _ACTIVE_TERM_PROC["proc"] = None
            return jsonify({"ok": False, "output": "Command timed out after 60s", "cwd": rel_cwd, "repl_mode": False})
        finally:
            _ACTIVE_TERM_PROC["proc"] = None
        raw_out = (stdout_str or "") + ("\n" + stderr_str if stderr_str else "")
        clean_out = re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "", raw_out).strip()
        if _ACTIVE_TERM_PROC.get("killed_by_ctrl_c"):
            out_msg = (clean_out + "\n" if clean_out else "") + "^C\nKeyboardInterrupt"
            return jsonify({"ok": False, "output": out_msg, "cwd": rel_cwd, "repl_mode": False})
        return jsonify({"ok": tproc.returncode == 0, "output": clean_out, "cwd": rel_cwd, "repl_mode": False})
    except Exception as e:
        _ACTIVE_TERM_PROC["proc"] = None
        return jsonify({"ok": False, "output": str(e), "cwd": rel_cwd, "repl_mode": False})


@app.route("/api/download-zip")
def api_download_zip():
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for root, dirs, files in os.walk(ROOT_DIR):
            rel_root = os.path.relpath(root, ROOT_DIR).replace("\\", "/")
            if rel_root != ".":
                parts = rel_root.split("/")
                if any(p in EXCLUDED_DIRS for p in parts):
                    continue
            for f in files:
                if f.endswith(".pyc") or f == ".DS_Store":
                    continue
                file_path = os.path.join(root, f)
                arcname = os.path.relpath(file_path, ROOT_DIR)
                zf.write(file_path, arcname)
    buf.seek(0)
    return Response(
        buf.getvalue(),
        mimetype="application/zip",
        headers={"Content-Disposition": "attachment; filename=TensorLang-LamaOS.zip"},
    )


DEFAULT_WEB_HOST = "127.0.0.1"
DEFAULT_WEB_PORT = 3000


def resolve_bind_config(argv=None, environ=None) -> Tuple[str, int]:
    """Resolve bind ``(host, port)`` defaulting safely to ``127.0.0.1:3000``."""
    env = environ if environ is not None else os.environ
    default_host = (env.get("TL_WEB_HOST") or DEFAULT_WEB_HOST).strip() or DEFAULT_WEB_HOST
    raw_port = env.get("TL_WEB_PORT") or env.get("PORT") or str(DEFAULT_WEB_PORT)
    try:
        default_port = int(raw_port)
    except ValueError:
        default_port = DEFAULT_WEB_PORT

    parser = argparse.ArgumentParser(prog="tensorlang-web-ide", add_help=False)
    parser.add_argument("--host", default=default_host)
    parser.add_argument("--port", type=int, default=default_port)
    parsed, _ = parser.parse_known_args(args=[] if argv is None and "pytest" in sys.modules else argv)
    return str(parsed.host), int(parsed.port)


def run_preview_server(argv=None):
    host, port = resolve_bind_config(argv=argv)
    print(f"Starting TensorLang VS Code Workbench & 60FPS Preview on http://{host}:{port}")
    app.run(host=host, port=port, threaded=True)


if __name__ == "__main__":
    run_preview_server(sys.argv[1:])
